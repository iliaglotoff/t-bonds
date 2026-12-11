"""HTTP API для мобильного клиента поверх пакета bond_agent.

Единственный интерфейс к агенту (прежний Streamlit-фронт перенесён в iOS):
пользователи и сессии, выбор модели, счета песочницы, декларация, чат с агентом
(события инструментов, таблицы, сжатие контекста, подсказка следующего вопроса),
база знаний и документы, проверка MCP, центр заявок и подтверждение заявки. Модель по-прежнему не может отправить заявку:
её отправляет только эндпоинт /v1/order/confirm по явному действию клиента.

    uvicorn mobile_api:app --host 127.0.0.1 --port 8090
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import contextlib
from uuid import UUID, uuid4
from weakref import WeakValueDictionary
import base64
import binascii
import json
import logging
import time
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from typing import Any, Literal, Callable

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query, Request, Path as PathParam
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from openai import OpenAIError

from bond_agent import api_v1 as wire
from bond_agent.agent import BondAgent
from bond_agent.alerts import AlertStore
from bond_agent.auth import AuthError, AuthStore, User
from bond_agent.basket import Basket, BasketStore
from bond_agent.basket_submit import (RETRY_BUDGET_S, ReconcileError, reconcile_leg, reconcile_order, submit_leg,
                                      submit_with_retries)
from bond_agent.brands import attach_basket_brands, brands_for
from bond_agent.mcp_gateway import TInvestMCPGateway, close_catalog_refreshes
from bond_agent import monitor_store
from bond_agent.monitor import MonitorUnavailable, run_monitor
from bond_agent.monitor_store import CONFIRMABLE, MonitorStore
from bond_agent.monitoring_preferences import MonitoringPreferencesRecord, MonitoringPreferencesStore
from bond_agent.portfolio_analytics import portfolio_reminders
from bond_agent.prompts import PROMPT_VERSION
from bond_agent.account_reads import account_scope, display_portfolio, previews
from bond_agent.config import PRODUCTION_MCP_URL, SANDBOX_MCP_URL, Settings
from bond_agent.context import auto_compact_conversation, conversation_size
from bond_agent.declaration import DeclarationStore
from bond_agent.diagnostics import inspect_mcp_tools
from bond_agent.documents import MAX_DOCUMENT_BYTES, DocumentStore
from bond_agent.errors import (
    MalformedToolCallError, ModelResponseTimeout, TInvestReadError,
    is_inflight_budget_error, is_provider_security_denial, is_retryable_model_error, safe_error_message,
)
from bond_agent.orders import OrderProposalStore, SandboxBuyOrder, order_validation_message
from bond_agent.portfolio_view import account_deals
from bond_agent.presentation import humanize_agent_response
from bond_agent.trading import TradeRejected, friendly_trade_error
from bond_agent.rag import RAGIndex
from bond_agent.readiness import demo_window
from bond_agent.source_cache import SourceCache, index_observations
from bond_agent.sandbox_accounts import (
    MAX_PAY_IN_RUB,
    _post as sandbox_post,
    create_sandbox_account,
    list_sandbox_accounts,
    money_to_rubles,
    pay_in_sandbox_account,
)
from bond_agent.table_artifacts import TableArtifactStore
from bond_agent.sandbox_provisioning import AUTO_ACCOUNT_PREFIX, SandboxProvisioner, wait_for_account
from bond_agent.trading import (
    cancel_confirmed_order,
    estimate_order,
    exchange_order_id,
    get_order_state,
    cancel_confirmed_stop_order,
    list_active_orders,
    list_stop_orders,
    mcp_data,
    order_rows,
    replace_confirmed_order,
    submit_confirmed_order,
)

@asynccontextmanager
async def lifespan(app):
    index = RAGIndex.from_settings(base_settings())
    worker = asyncio.create_task(index_observations(SourceCache(), index))
    watcher = asyncio.create_task(_monitor_loop())
    provisioner = asyncio.create_task(SandboxProvisioner(auth_store(), base_settings()).run())
    app.state.sandbox_provisioning = True
    try:
        yield
    finally:
        worker.cancel()
        watcher.cancel()
        provisioner.cancel()
        app.state.sandbox_provisioning = False
        with contextlib.suppress(asyncio.CancelledError):
            await worker
        with contextlib.suppress(asyncio.CancelledError):
            await watcher
        with contextlib.suppress(asyncio.CancelledError):
            await provisioner
        from bond_agent.invest_transport import close_clients
        from bond_agent.mcp_transport import close_mcp_connections
        await close_catalog_refreshes()
        await close_mcp_connections()
        await close_clients()
        # The thread running the last optional index operation may still be finishing;
        # its client is left alive until process shutdown rather than closed mid-write.

app = FastAPI(title="Bond Agent mobile API", version="1.0.0", lifespan=lifespan, responses={
    code: {"model": wire.Error, "description": description}
    for code, description in {
        400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 409: "Conflict",
        413: "Content Too Large", 422: "Unprocessable Content", 502: "Bad Gateway",
    }.items()
})


@lru_cache
def base_settings() -> Settings:
    return Settings()


def auth_store() -> AuthStore:
    s = base_settings()
    return _postgres_auth(s.auth_db_path, s.auth_dsn) if s.auth_dsn is not None else AuthStore(s.auth_db_path)


@lru_cache(maxsize=4)
def _postgres_auth(path, dsn: str) -> AuthStore:
    return AuthStore(path, dsn)


class Ctx:
    def __init__(self, user: User, settings: Settings, store: AuthStore) -> None:
        self.user = user
        self.settings = settings
        self.store = store

    def error(self, exc: Exception, status: int = 502) -> HTTPException:
        s = self.settings
        detail = safe_error_message(_root(exc), s.t_invest_token, s.openrouter_api_key)
        if status >= 500:
            logging.getLogger(__name__).warning("Data request failed: %s", detail)
            detail = "Не удалось получить данные. Попробуйте немного позже."
        return HTTPException(status, detail)

    def owned_account(self, account_id: str) -> str:
        accounts = (
            self.store.list_sandbox_accounts(self.user.user_id)
            if self.settings.is_sandbox
            else self.store.list_production_accounts(self.user.user_id)
        )
        if account_id not in accounts:
            raise HTTPException(403, "Этот счёт не привязан к пользователю")
        return account_id


def _root(exc: BaseException) -> BaseException:
    """Достаёт исходную ошибку из ExceptionGroup (anyio/MCP заворачивают её в TaskGroup)."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return exc


def ctx(authorization: str = Header(default="")) -> Ctx:
    token = authorization.removeprefix("Bearer ").strip()
    store = auth_store()
    session = store.session_context(token)
    if session is None:
        raise HTTPException(401, "Нужен вход")
    base = base_settings()
    user = session.user
    owner = base.production_owner_username.strip().lower()
    production_ready = bool(
        base.allow_production_mcp
        and base.production_t_invest_token.strip()
        and owner
        and user.username.lower() == owner
    )
    if session.trading_mode == "production" and production_ready:
        update: dict[str, Any] = {
            "t_invest_mcp_url": PRODUCTION_MCP_URL,
            "t_invest_token": base.production_t_invest_token.strip(),
            "sandbox_account_id": session.production_account_id,
        }
    else:
        update = {
            "t_invest_mcp_url": SANDBOX_MCP_URL,
            "sandbox_account_id": session.sandbox_account_id,
        }
    preferred = session.preferred_model
    if preferred and preferred in model_options(base, ""):
        update |= {"openrouter_model": preferred, "openrouter_research_model": preferred}
    settings = base.for_user(user.user_id).model_copy(update=update)
    return Ctx(user, settings, store)


PAID_MODELS = {"openai/gpt-oss-120b", "openai/gpt-4o-mini"}


def model_options(s: Settings, preferred: str) -> list[str]:
    """Тот же список моделей, что предлагал прежний веб-интерфейс."""
    candidates = [
        s.openrouter_model,
        s.openrouter_research_model,
        "openai/gpt-oss-120b:free",
        "openai/gpt-oss-20b:free",
        *s.openrouter_fallback_model_list,
    ]
    if s.allow_paid_openrouter_models:
        candidates.extend(["openai/gpt-oss-120b", "openai/gpt-4o-mini"])
    options = list(dict.fromkeys(candidates))
    preferred_allowed = s.allow_paid_openrouter_models or (
        preferred == "openrouter/free" or preferred.endswith(":free")
    )
    if preferred and preferred_allowed and preferred not in options:
        options.insert(0, preferred)
    return options


def require_account(c: "Ctx") -> str:
    if not c.settings.sandbox_account_id:
        raise HTTPException(409, "Сначала выберите счёт")
    return c.settings.sandbox_account_id


def require_production_owner(c: "Ctx") -> None:
    if c.settings.is_sandbox:
        return
    owner = c.settings.production_owner_username.strip().lower()
    if not owner or c.user.username.lower() != owner:
        raise HTTPException(403, "Боевой счёт доступен только владельцу")


def _money(value: Any) -> float:
    return float(money_to_rubles(value)) if value else 0.0


def _order_json(order: SandboxBuyOrder | None) -> dict | None:
    if order is None:
        return None
    data = order.model_dump(mode="json")
    data["confirmation_code"] = order.confirmation_code
    return data


# ---------- служебное ----------

@app.get("/v1/health", response_model=wire.Health, response_model_exclude_unset=True)
def health() -> dict:
    s = base_settings()
    return {"ok": True, "sandbox": s.is_sandbox, "trading": "sandbox" if s.is_sandbox else "production",
            "production_available": bool(s.allow_production_mcp and s.production_t_invest_token.strip()
                                         and s.production_owner_username.strip()),
            "production_trading": bool(s.allow_production_mcp and s.allow_production_trading),
            "max_trade_amount_rub": s.max_trade_amount_rub, "model": s.openrouter_model,
            "prompt_version": PROMPT_VERSION, "mcp_url": s.t_invest_mcp_url}


@app.get("/v1/readiness", response_model=wire.Readiness, response_model_exclude_unset=True)
def readiness(c: Ctx = Depends(ctx)) -> dict:
    require_production_owner(c)
    window = demo_window()
    checks = {
        "model_key": bool(c.settings.openrouter_api_key),
        "t_invest_token": bool(c.settings.t_invest_token),
        "account_selected": bool(c.settings.sandbox_account_id),
        "owner_confirmed": c.settings.is_sandbox or c.user.username.lower() == c.settings.production_owner_username.strip().lower(),
        "production_limit": c.settings.is_sandbox or c.settings.max_trade_amount_rub > 0,
    }
    return {
        **window,
        "ready": all(checks.values()) and window["market_open"],
        "checks": checks,
        "trading": "sandbox" if c.settings.is_sandbox else "production",
        "max_trade_amount_rub": c.settings.max_trade_amount_rub,
        "note": "Перед показом выполните два полных прогона; резервная запись хранится отдельно.",
    }


@app.get("/v1/auth/me", response_model=wire.Me, response_model_exclude_unset=True)
def current_user(c: Ctx = Depends(ctx)) -> dict:
    return {"user": {"id": c.user.user_id, "username": c.user.username}}


def _monitoring_settings_store(c: Ctx, account_id: str, environment: str) -> MonitoringPreferencesStore:
    actual = "sandbox" if c.settings.is_sandbox else "production"
    if environment != actual:
        raise HTTPException(409, "Торговый режим изменился. Откройте настройки заново")
    require_production_owner(c)
    c.owned_account(account_id)
    return MonitoringPreferencesStore(c.store, c.user.user_id, environment, account_id)


def _monitoring_settings_response(c: Ctx, record: MonitoringPreferencesRecord, account_id: str,
                                  environment: str) -> wire.MonitoringSettingsResponse:
    alerts = AlertStore(c.store)
    available, push = alerts.status() if c.settings.alert_worker_enabled else (False, False)
    if environment == "production":
        available = available and alerts.weekly_available()
        push = available and push
    active = record.activated and available
    return wire.MonitoringSettingsResponse(
        account_id=account_id, environment=environment, revision=record.revision,
        updated_at=record.updated_at,
        settings=wire.MonitoringSettings.model_validate(record.settings or {}),
        activation_status="active" if active else "paused" if record.activated else "draft",
        background_available=available,
        background_active=active, push_available=push,
        note=("Работает недельный мониторинг кредитного риска эмитентов." if active and environment == "production" else
              "Можно включить недельный мониторинг кредитного риска." if available and environment == "production" else
              "Воркер проверяет счёт песочницы по расписанию." if active else
              "Мониторинг доступен в песочнице. Включите его для этого счёта." if available else
              "Фоновая служба сейчас недоступна для этого счёта. Параметры можно сохранить."),
    )


@app.get("/v1/accounts/{account_id}/monitoring-settings", response_model=wire.MonitoringSettingsResponse)
def get_monitoring_settings(
    account_id: str = PathParam(pattern=r"^[A-Za-z0-9_.:-]{1,128}$"),
    environment: Literal["sandbox", "production"] = Query(), c: Ctx = Depends(ctx),
) -> wire.MonitoringSettingsResponse:
    store = _monitoring_settings_store(c, account_id, environment)
    return _monitoring_settings_response(c, store.read(), account_id, environment)


@app.put("/v1/accounts/{account_id}/monitoring-settings", response_model=wire.MonitoringSettingsResponse)
def put_monitoring_settings(
    body: wire.MonitoringSettingsUpdate,
    account_id: str = PathParam(pattern=r"^[A-Za-z0-9_.:-]{1,128}$"),
    environment: Literal["sandbox", "production"] = Query(), c: Ctx = Depends(ctx),
) -> wire.MonitoringSettingsResponse:
    store = _monitoring_settings_store(c, account_id, environment)
    if body.start_monitoring and (
        (environment == "production" and not AlertStore(c.store).weekly_available()) or not body.settings.enabled or not c.settings.alert_worker_enabled
        or not AlertStore(c.store).status()[0]
    ):
        raise HTTPException(409, "Для запуска включите мониторинг и дождитесь готовности фоновой службы")
    try:
        record = store.save(body.settings.model_dump(mode="json"), body.revision, body.start_monitoring)
    except AuthError as exc:
        raise HTTPException(409, str(exc)) from exc
    return _monitoring_settings_response(c, record, account_id, environment)


@app.put("/v1/push/device", response_model=wire.OK)
def register_push_device(body: wire.PushDeviceInput, authorization: str = Header(default=""),
                         c: Ctx = Depends(ctx)) -> dict:
    AlertStore(c.store).devices(c.user.user_id, authorization.removeprefix("Bearer ").strip(),
                                body.installation_id, body.token, body.environment)
    return {"ok": True}


@app.delete("/v1/push/device", response_model=wire.OK)
def unregister_push_device(installation_id: str = Query(pattern=r"^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$"),
                           c: Ctx = Depends(ctx)) -> dict:
    AlertStore(c.store).devices(c.user.user_id, "", installation_id, None)
    return {"ok": True}


@app.post("/v1/accounts/{account_id}/test-alert", response_model=wire.TestAlertScheduled)
def schedule_test_alert(body: wire.TestAlertInput, account_id: str = PathParam(pattern=r"^[A-Za-z0-9_.:-]{1,128}$"),
                        authorization: str = Header(default=""), c: Ctx = Depends(ctx)) -> dict:
    if not c.settings.is_sandbox:
        raise HTTPException(403, "Тестовые уведомления доступны в песочнице")
    c.owned_account(account_id)
    alerts = AlertStore(c.store)
    if not c.settings.alert_worker_enabled or not alerts.status()[1]:
        raise HTTPException(409, "APNs пока не готов к отправке push")
    try:
        event, due = alerts.test_alert(c.user.user_id, account_id, authorization.removeprefix("Bearer ").strip(),
                                       body.installation_id, time.time(),
                                       allow_development=c.settings.apns_allow_development)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"event_id": event, "deliver_after": due}


def _trading_mode_payload(c: Ctx) -> dict:
    base = base_settings()
    owner = base.production_owner_username.strip().lower()
    is_owner = bool(owner and c.user.username.lower() == owner)
    configured = bool(base.allow_production_mcp and base.production_t_invest_token.strip())
    enabled = bool(configured and is_owner)
    if not configured:
        reason = "На сервере не настроен отдельный токен реального счёта"
    elif not is_owner:
        reason = "Реальный счёт доступен только владельцу"
    else:
        reason = ""
    return {
        "selected": "sandbox" if c.settings.is_sandbox else "production",
        "options": [
            {"id": "sandbox", "label": "Песочница", "enabled": True, "reason": ""},
            {"id": "production", "label": "Реальный счёт", "enabled": enabled, "reason": reason},
        ],
        "production_trading": bool(enabled and base.allow_production_trading),
        "max_trade_amount_rub": base.max_trade_amount_rub,
        "confirmation_required": True,
    }


@app.get("/v1/trading-mode", response_model=wire.TradingMode, response_model_exclude_unset=True)
def get_trading_mode(c: Ctx = Depends(ctx)) -> dict:
    return _trading_mode_payload(c)


class TradingModeChoice(BaseModel):
    mode: Literal["sandbox", "production"]


@app.put("/v1/trading-mode", response_model=wire.TradingMode, response_model_exclude_unset=True)
def put_trading_mode(body: TradingModeChoice, c: Ctx = Depends(ctx)) -> dict:
    if body.mode == "production":
        payload = _trading_mode_payload(c)
        production = next(option for option in payload["options"] if option["id"] == "production")
        if not production["enabled"]:
            raise HTTPException(403, production["reason"])
    c.store.set_trading_mode(c.user.user_id, body.mode)
    # Возвращаем состояние нового режима, не выполняя никаких торговых действий.
    payload = _trading_mode_payload(c)
    payload["selected"] = body.mode
    return payload


class ProfileState(BaseModel):
    state: dict[str, Any]
    revision: int = Field(ge=0)


@app.get("/v1/state", response_model=wire.ProfileState, response_model_exclude_unset=True)
def profile_state(c: Ctx = Depends(ctx)) -> dict:
    return c.store.read_state(c.user.user_id)


@app.put("/v1/state", response_model=wire.Revision, response_model_exclude_unset=True)
def save_profile_state(body: ProfileState, c: Ctx = Depends(ctx)) -> dict:
    try:
        revision = c.store.write_state(c.user.user_id, body.state, body.revision)
    except (AuthError, ValueError) as exc:
        raise HTTPException(409 if "другом устройстве" in str(exc) else 422, str(exc)) from exc
    return {"revision": revision}


@app.get("/v1/chat/history", response_model=wire.ChatHistory, response_model_exclude_unset=True)
def chat_history(c: Ctx = Depends(ctx)) -> dict:
    from bond_agent.rebalance_summary import readable_history
    data = c.store.read_state(c.user.user_id, "chat")
    history = readable_history(data["state"] or {"messages": [], "context": []})
    history.pop("focus", None)
    history.pop("attachment_epoch", None)
    return {**history, "revision": data["revision"]}


@app.delete("/v1/chat/history", response_model=wire.OK, response_model_exclude_unset=True)
async def clear_chat_history(c: Ctx = Depends(ctx)) -> dict:
    async with _chat_lock(c.user.user_id):
        current = c.store.read_state(c.user.user_id, "chat")
        c.store.write_state(c.user.user_id, {"messages": [], "context": [], "attachment_epoch": uuid4().hex},
                            current["revision"], "chat")
        return {"ok": True}


# ---------- модель ----------

@app.get("/v1/model", response_model=wire.ModelInfo, response_model_exclude_unset=True)
def get_model(c: Ctx = Depends(ctx)) -> dict:
    s = base_settings()
    preferred = c.store.get_preferred_model(c.user.user_id)
    options = model_options(s, preferred)
    selected = preferred if preferred in options else options[0]
    return {"selected": selected, "options": [{"id": m, "paid": m in PAID_MODELS} for m in options],
            "fallback": list(s.fallback_models_for(selected))}


class ModelChoice(BaseModel):
    model: str = Field(min_length=1, max_length=200)


@app.put("/v1/model", response_model=wire.ModelInfo, response_model_exclude_unset=True)
def put_model(body: ModelChoice, c: Ctx = Depends(ctx)) -> dict:
    if body.model not in model_options(base_settings(), ""):
        raise HTTPException(422, "Такой модели нет в списке")
    c.store.set_preferred_model(c.user.user_id, body.model)
    return get_model(c)


# ---------- вход ----------

class Credentials(BaseModel):
    username: str
    password: str


@app.post("/v1/auth/register", response_model=wire.Session, response_model_exclude_unset=True)
def register(body: Credentials) -> dict:
    store = auth_store()
    try:
        store.register(body.username, body.password)
    except AuthError as exc:
        raise HTTPException(400, str(exc)) from exc
    return login(body)


@app.post("/v1/auth/login", response_model=wire.Session, response_model_exclude_unset=True)
def login(body: Credentials) -> dict:
    session = auth_store().authenticate(body.username, body.password)
    if session is None:
        raise HTTPException(401, "Неверный логин или пароль")
    return {"token": session.token, "user": {"id": session.user.user_id, "username": session.user.username}}


@app.post("/v1/auth/logout", response_model=wire.OK, response_model_exclude_unset=True)
def logout(c: Ctx = Depends(ctx), authorization: str = Header(default="")) -> dict:
    c.store.logout(authorization.removeprefix("Bearer ").strip())
    return {"ok": True}


# ---------- счета песочницы ----------

@app.get("/v1/accounts", response_model=wire.Accounts, response_model_exclude_unset=True)
async def accounts(c: Ctx = Depends(ctx)) -> dict:
    if not c.settings.is_sandbox:
        require_production_owner(c)
        from bond_agent.invest_read import read
        from bond_agent.sandbox_accounts import account_value
        try:
            payload = await read(c.settings, "UsersService", "GetAccounts", {"status": "ACCOUNT_STATUS_OPEN"})
        except Exception as exc:  # noqa: BLE001
            raise c.error(exc) from exc
        rows = payload.get("accounts") if isinstance(payload.get("accounts"), list) else []
        from bond_agent.concurrency import bounded_map

        async def load(row):
            account_id = str(row["id"])
            c.store.assign_production_account(c.user.user_id, account_id)
            balance = 0.0
            try:
                portfolio_data = await display_portfolio(c.settings, account_id, lambda: read(
                    c.settings, "OperationsService", "GetPortfolio", {"accountId": account_id}))
                balance = float(account_value(portfolio_data))
            except Exception:  # noqa: BLE001 — счёт всё равно должен остаться доступен для выбора
                pass
            return {"id": account_id, "name": str(row.get("name") or "Брокерский счёт"), "balance": balance}
        items = await bounded_map(load, [row for row in rows if isinstance(row, dict) and row.get("id")], limit=4)
        selected = c.settings.sandbox_account_id
        if items and selected not in {item["id"] for item in items}:
            selected = items[0]["id"]
            c.store.set_production_account(c.user.user_id, selected)
        return {"selected": selected or None, "accounts": items, "max_pay_in": 0}
    owned = set(c.store.list_sandbox_accounts(c.user.user_id))
    if not owned and (reason := SandboxProvisioner(c.store, c.settings).pause_reason()):
        raise HTTPException(409, reason)
    if not owned and getattr(app.state, "sandbox_provisioning", False):
        await wait_for_account(c.store, c.user.user_id)
        owned = set(c.store.list_sandbox_accounts(c.user.user_id))
    try:
        remote = await list_sandbox_accounts(c.settings, owned_ids=owned) if owned else []
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc
    items = [{**a, "name": _account_name(a.get("name")), "balance": float(a["balance"])}
             for a in remote if a["id"] in owned]
    selected = c.settings.sandbox_account_id
    if items and selected not in {a["id"] for a in items}:
        selected = items[0]["id"]
        c.store.set_sandbox_account(c.user.user_id, selected)
    return {"selected": selected or None, "accounts": items, "max_pay_in": MAX_PAY_IN_RUB}


# Песочница не умеет переименовывать счета: счета, открытые до переименования продукта,
# показываем под текущим именем.
LEGACY_ACCOUNT_NAMES = {"Облигационный агент": "T-Bonds"}


def _account_name(name: Any) -> str:
    if isinstance(name, str) and name.startswith(AUTO_ACCOUNT_PREFIX):
        return "T-Bonds"
    return LEGACY_ACCOUNT_NAMES.get(str(name or ""), str(name or ""))


_instrument_names: dict[str, str] = {}


async def _bond_names(c: "Ctx", positions: list[dict]) -> dict[str, str]:
    """Resolve metadata by provider identity in bounded parallel reads in either mode."""
    from bond_agent.concurrency import bounded_map
    from bond_agent.portfolio_view import _bond, _instrument

    def key(p):
        return str(p.get("instrumentUid") or p.get("figi") or p.get("ticker") or "")

    missing = {key(p): p for p in positions if key(p) and p.get("instrumentType") == "bond"
               and key(p) not in _instrument_names}

    async def load(p):
        try:
            if p.get("instrumentUid"):
                info = await _bond(c.settings, p["instrumentUid"])
            elif p.get("figi"):
                info = await _instrument(c.settings, "", p["figi"])
            else:
                return  # No verified ID: the existing ticker is still available for display.
            if info.get("name"):
                _instrument_names[key(p)] = str(info["name"])
        except Exception:  # optional metadata must not turn a successful balance read into an error
            pass
    await bounded_map(load, missing.values(), limit=4)
    return _instrument_names


class NewAccount(BaseModel):
    name: str = ""


@app.post("/v1/accounts", response_model=wire.NewAccount, response_model_exclude_unset=True)
async def new_account(body: NewAccount, c: Ctx = Depends(ctx)) -> dict:
    if not c.settings.is_sandbox:
        raise HTTPException(403, "Создание и пополнение доступны только для счёта песочницы")
    if not c.store.list_sandbox_accounts(c.user.user_id):
        # Coordinate the old client's manual button with automatic first-account creation.
        provisioner = SandboxProvisioner(c.store, c.settings)
        provisioner.enqueue_missing()
        account_id = await provisioner.ensure(c.user.user_id)
        if not account_id:
            account_id = await wait_for_account(c.store, c.user.user_id)
        if not account_id:
            raise HTTPException(409, provisioner.pause_reason() or "Создание личного счёта ещё не подтверждено T-Invest. Обновите список позже.")
        return {"id": account_id, "selected": account_id}
    if body.name.strip().startswith(AUTO_ACCOUNT_PREFIX):
        raise HTTPException(400, "Это название зарезервировано для автоматического создания счёта")
    try:
        account_id = await create_sandbox_account(c.settings, body.name or c.user.username)
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc
    c.store.assign_sandbox_account(c.user.user_id, account_id)
    c.store.set_sandbox_account(c.user.user_id, account_id)
    return {"id": account_id, "selected": account_id}


@app.post("/v1/accounts/{account_id}/select", response_model=wire.SelectedAccount, response_model_exclude_unset=True)
def select_account(account_id: str, c: Ctx = Depends(ctx)) -> dict:
    if c.settings.is_sandbox:
        c.store.set_sandbox_account(c.user.user_id, c.owned_account(account_id))
    else:
        require_production_owner(c)
        c.store.set_production_account(c.user.user_id, c.owned_account(account_id))
    return {"selected": account_id}


class PayIn(BaseModel):
    amount_rub: int = Field(ge=1, le=MAX_PAY_IN_RUB)


@app.post("/v1/accounts/{account_id}/pay-in", response_model=wire.PayIn, response_model_exclude_unset=True)
async def pay_in(account_id: str, body: PayIn, c: Ctx = Depends(ctx)) -> dict:
    if not c.settings.is_sandbox:
        raise HTTPException(403, "Пополнение через приложение доступно только в песочнице")
    try:
        balance = await pay_in_sandbox_account(c.settings, c.owned_account(account_id), body.amount_rub)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc
    return {"balance": float(balance)}


@app.get("/v1/accounts/{account_id}/overview", response_model=wire.Overview, response_model_exclude_unset=True)
async def portfolio_overview_endpoint(account_id: str, period: str = "month", c: Ctx = Depends(ctx)) -> dict:
    """Портфель песочницы с динамикой стоимости за период: day, week, month, 6m, year, all."""
    from bond_agent.bond_catalog import warm
    from bond_agent.knowledge_tools import KnowledgeTools
    from bond_agent.portfolio_view import portfolio_overview

    knowledge = None
    with contextlib.suppress(Exception):  # каталог «Облигаций» собирается заранее, пока клиент смотрит портфель
        knowledge = KnowledgeTools(_rag(c), c.settings.documents_dir)
        warm(c.settings, knowledge)
    try:
        rules = DeclarationStore(c.settings.declaration_path).get()
        limit = float(rules.max_issuer_share_pct) if rules else None
        result = await portfolio_overview(c.settings, c.owned_account(account_id), period, issuer_limit_pct=limit,
                                          knowledge=knowledge)
        with contextlib.suppress(Exception):  # купоны для вкладки «Налоги» готовятся, пока клиент смотрит портфель
            from bond_agent.taxes import warm_coupons
            warm_coupons(c.settings, account_id, [f"{p['ticker']}_{p['class_code']}" for p in result.get("positions") or []
                                                  if p.get("ticker") and p.get("class_code") and p.get("instrument_type", "bond") == "bond"])
        return result
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc


@app.get("/v1/accounts/{account_id}/taxes", response_model=wire.TaxSummary, response_model_exclude_unset=True)
async def taxes_endpoint(account_id: str, c: Ctx = Depends(ctx)) -> dict:
    """Налоги по счёту: удержано за год, прогноз с купонов и налог при продаже по каждой бумаге."""
    from bond_agent.taxes import tax_summary

    try:
        return await tax_summary(c.settings, c.owned_account(account_id))
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc


@app.get("/v1/accounts/{account_id}/yield", response_model=wire.PortfolioYield, response_model_exclude_unset=True)
async def portfolio_yield_endpoint(account_id: str, c: Ctx = Depends(ctx)) -> dict:
    """Средневзвешенная доходность облигаций на счёте: основа прогноза инвестиционных целей."""
    from bond_agent.portfolio_yield import portfolio_yield

    try:
        return await portfolio_yield(c.settings, c.owned_account(account_id))
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc


@app.get("/v1/accounts/{account_id}/portfolio", response_model=wire.Portfolio, response_model_exclude_unset=True)
async def portfolio(account_id: str, c: Ctx = Depends(ctx)) -> dict:
    if not c.settings.is_sandbox:
        require_production_owner(c)
        c.owned_account(account_id)
        from bond_agent.invest_read import read
        try:
            data = await display_portfolio(c.settings, account_id, lambda: read(
                c.settings, "OperationsService", "GetPortfolio", {"accountId": account_id}))
        except Exception as exc:  # noqa: BLE001
            raise c.error(exc) from exc
    else:
        try:
            c.owned_account(account_id)
            data = await display_portfolio(c.settings, account_id, lambda: sandbox_post(
                c.settings, "GetSandboxPortfolio", {"accountId": account_id}))
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise c.error(exc) from exc
    names = await _bond_names(c, [p for p in data.get("positions", []) if isinstance(p, dict)])
    positions = [
        {
            "instrument_uid": p.get("instrumentUid") or p.get("figi"),
            "name": names.get(str(p.get("instrumentUid") or p.get("figi") or p.get("ticker") or "")),
            "figi": p.get("figi"),
            "ticker": p.get("ticker"),
            "instrument_type": p.get("instrumentType"),
            "quantity": float(money_to_rubles(p.get("quantity"))) if isinstance(p.get("quantity"), dict) else float(p.get("quantity") or 0),
            "current_price": _money(p.get("currentPrice")),
            "average_price": _money(p.get("averagePositionPrice")),
            "nkd": _money(p.get("currentNkd")),
            "expected_yield": float(money_to_rubles(p.get("expectedYield"))) if p.get("expectedYield") else 0.0,
        }
        for p in data.get("positions", [])
        if isinstance(p, dict)
    ]
    from bond_agent.sandbox_accounts import account_value
    return {
        "account_id": account_id,
        "total": float(account_value(data)),
        "bonds": _money(data.get("totalAmountBonds")),
        "currencies": _money(data.get("totalAmountCurrencies")),
        "expected_yield": float(money_to_rubles(data.get("expectedYield"))) if isinstance(data.get("expectedYield"), dict) else 0.0,
        "positions": positions,
    }


# ---------- декларация ----------

@app.get("/v1/declaration", response_model=wire.Declaration, response_model_exclude_unset=True)
def get_declaration(c: Ctx = Depends(ctx)) -> dict:
    d = DeclarationStore(c.settings.declaration_path).get()
    return {"declaration": d.model_dump(mode="json") if d else None}


@app.put("/v1/declaration", response_model=wire.Declaration, response_model_exclude_unset=True)
def put_declaration(body: wire.DeclarationInput, c: Ctx = Depends(ctx)) -> dict:
    payload = {k: v for k, v in body.model_dump(exclude_unset=True).items() if k not in {"confirmed", "updated_at"}}
    if payload.get("coupon_policy") == "payout":  # имя из мобильного клиента
        payload["coupon_policy"] = "cash"
    try:
        # Присланные поля заменяют прежние, остальные (например, поручения агенту) остаются.
        d = DeclarationStore(c.settings.declaration_path).merge_draft(payload)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, str(exc)) from exc
    return {"declaration": d.model_dump(mode="json")}


class InstructionBody(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    # Вид и значение — из карточки поручения в чате; без них поручение сохраняется текстом.
    kind: Literal["text", "coupons", "sector", "gov_share", "issuer_limit", "deadline"] = "text"
    value: str | None = Field(default=None, max_length=60)
    due_date: date | None = None
    amount_rub: float | None = Field(default=None, gt=0, le=1_000_000_000)


@app.post("/v1/profile/instructions", response_model=wire.Declaration, response_model_exclude_unset=True)
def add_instruction(body: InstructionBody, background: BackgroundTasks, c: Ctx = Depends(ctx)) -> dict:
    """Поручение агенту от клиента: хранится в профиле и учитывается в ответах и при ведении портфеля."""
    if not body.text.strip():
        raise HTTPException(422, "Пустое поручение")
    try:
        d = DeclarationStore(c.settings.declaration_path).add_instruction(
            body.text, kind=body.kind, value=body.value, due_date=body.due_date, amount_rub=body.amount_rub)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, str(exc)) from exc
    if c.settings.sandbox_account_id and body.kind != "text":
        # Поручение изменило профиль или поставило срок — сразу сверяем с ним счёт.
        background.add_task(_monitor_quietly, c.settings, c.settings.sandbox_account_id)
    return {"declaration": d.model_dump(mode="json")}


@app.delete("/v1/profile/instructions/{instruction_id}", response_model=wire.Declaration, response_model_exclude_unset=True)
def remove_instruction(instruction_id: str, c: Ctx = Depends(ctx)) -> dict:
    d = DeclarationStore(c.settings.declaration_path).remove_instruction(instruction_id)
    if d is None:
        raise HTTPException(404, "Профиля пока нет")
    return {"declaration": d.model_dump(mode="json")}


@app.post("/v1/declaration/confirm", response_model=wire.Declaration, response_model_exclude_unset=True)
def confirm_declaration(background: BackgroundTasks, c: Ctx = Depends(ctx)) -> dict:
    # Подтверждает только клиент кнопкой в приложении; у модели такого инструмента нет.
    d = DeclarationStore(c.settings.declaration_path).confirm()
    if d is None:
        raise HTTPException(404, "Профиля пока нет")
    if c.settings.sandbox_account_id:
        # Профиль подтверждён — сразу сверяем с ним счёт. Ответ клиенту сверку не ждёт.
        background.add_task(_monitor_quietly, c.settings, c.settings.sandbox_account_id)
    return {"declaration": d.model_dump(mode="json")}


# ---------- чат с агентом ----------

class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=20_000)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=200)


def _friendly_error(exc: Exception) -> str:
    exc = _root(exc)
    if isinstance(exc, TInvestReadError):
        return "T‑Invest не ответил на запрос данных. Попробуйте ещё раз немного позже."
    if isinstance(exc, (OpenAIError, MalformedToolCallError, ModelResponseTimeout)):
        if is_inflight_budget_error(exc):
            return "Сейчас слишком много запросов. Подождите немного и повторите сообщение."
        if is_provider_security_denial(exc):
            return "Не удалось подготовить ответ на этот запрос. Попробуйте переформулировать вопрос."
        if is_retryable_model_error(exc):
            return "Сервис модели сейчас недоступен. Повторите запрос позже или выберите другую модель в настройках."
    return "Источник данных сейчас недоступен. Попробуйте ещё раз немного позже."


def _context_meter(conversation: list[dict], s: Settings, compacted: bool) -> dict:
    used = conversation_size(conversation)
    return {"used": used, "capacity": s.max_history_chars, "percent": min(100, round(used * 100 / s.max_history_chars)),
            "trigger_pct": s.context_compact_trigger_pct, "compacted": compacted}


_chat_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
_stream_tasks: set[asyncio.Task] = set()
_CHAT_BRANDS_TIMEOUT = 0.4
_CHAT_TIMED_TOOLS = {
    "invest_list_bonds": "catalog",
    "invest_get_market_values": "market",
    "lookup_credit_ratings": "ratings",
}
_chat_timing_logger = logging.getLogger("uvicorn.error.tbonds.chat")


def _chat_lock(user_id: str) -> asyncio.Lock:
    lock = _chat_locks.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _chat_locks[user_id] = lock
    return lock


@app.post("/v1/chat", response_model=wire.ChatReply, response_model_exclude_unset=True)
async def chat(body: ChatRequest, c: Ctx = Depends(ctx)) -> dict:
    async with _chat_lock(c.user.user_id):
        return await _chat_turn(body, c)


def _public_progress(event: dict) -> str:
    name = event.get("tool", "")
    progress = {
        "invest_list_accounts": "Получаю список счетов",
        "invest_get_portfolio": "Загружаю портфель",
        "invest_get_positions": "Загружаю позиции счёта",
        "invest_get_orders": "Проверяю активные заявки",
        "invest_get_order_state": "Уточняю статус заявки",
        "invest_list_bonds": "Ищу подходящие облигации",
        "invest_find_instrument": "Нахожу выпуск облигации",
        "invest_get_bond": "Проверяю параметры выпуска",
        "invest_get_bond_events": "Проверяю выплаты и погашение",
        "invest_get_market_values": "Получаю цены и доходности",
        "invest_get_orderbook": "Проверяю текущие котировки",
        "invest_get_last_trades": "Проверяю последние сделки",
        "invest_get_max_lots": "Проверяю доступное количество",
        "invest_get_order_price": "Рассчитываю стоимость заявки",
        "lookup_credit_ratings": "Проверяю кредитные рейтинги",
        "list_documents": "Проверяю загруженные документы",
        "search_documents": "Ищу в документах",
        "read_csv_document": "Читаю строки таблицы",
        "web_fetch": "Открываю источник",
        "rag_search": "Ищу в базе знаний",
        "rag_index_url": "Сохраняю источник в базе знаний",
        "publish_table": "Собираю таблицу результатов",
        "get_declaration": "Проверяю инвестиционный профиль",
        "save_declaration_draft": "Обновляю инвестиционный профиль",
        "prepare_sandbox_buy_order": "Готовлю заявку",
        "prepare_trade_order": "Готовлю заявку",
    }
    return progress.get(name, "Проверяю данные")


@app.post("/v1/chat/stream", response_class=StreamingResponse,
          responses={200: {"description": "SSE: status/text snapshots, then exactly one done or error",
                           "content": {"text/event-stream": {"schema": {"type": "string"}}}}})
async def chat_stream(body: ChatRequest, c: Ctx = Depends(ctx)) -> StreamingResponse:
    async def events():
        queue: asyncio.Queue = asyncio.Queue(maxsize=16)

        def emit(item: dict | None):
            if item is not None:
                item = wire.stream_event.validate_python(item).model_dump(mode="json", exclude_unset=True)
            # Snapshots replace each other: a slow/disconnected client must not
            # retain every earlier copy of the same growing answer in memory.
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(item)

        async def produce():
            try:
                async with _chat_lock(c.user.user_id):
                    result = await _chat_turn(body, c, emit)
                # Internal events remain in the server history, never in the stream.
                emit({"type": "done", "result": {**result, "events": []}})
            except Exception:
                emit({"type": "error", "text": "Не удалось получить ответ. Попробуйте ещё раз."})
            finally:
                emit(None)

        task = asyncio.create_task(produce())
        # Finish and save the answer even if the app disconnects or closes.
        _stream_tasks.add(task)
        task.add_done_callback(_stream_tasks.discard)
        yield ": connected\n\n"
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=10)
            except TimeoutError:
                yield ": keepalive\n\n"
                continue
            if item is None:
                return
            yield "data: " + json.dumps(item, ensure_ascii=False) + "\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no",
    })


async def _chat_turn(body: ChatRequest, c: Ctx, update: Callable[[dict], None] | None = None) -> dict:
    from dataclasses import asdict, replace
    from bond_agent.chat_focus import ChatFocus
    from bond_agent.chat_documents import ChatDocuments
    from bond_agent.portfolio_commands import COMMANDS, portfolio_command

    started = time.perf_counter()
    s = c.settings
    incoming = [m.model_dump() for m in body.messages]
    latest = incoming[-1]
    command = latest["content"].strip().lower() if latest["role"] == "user" else ""
    slash = command.startswith("/")
    chat_state = c.store.read_state(c.user.user_id, "chat")
    stored = chat_state["state"] or {}
    from bond_agent.sale_plan import sale_error_explanation
    focus = ChatFocus.load(s, stored.get("focus"))
    scope_changed = "focus" in stored and not focus.in_scope(stored["focus"])
    previous_sale_error = None if scope_changed else sale_error_explanation(incoming[-1]["content"], stored.get("messages") or [])
    if scope_changed:
        incoming = incoming[-1:]
    elif stored.get("context"):
        incoming = [*stored["context"], incoming[-1]]
    conversation, compacted = auto_compact_conversation(
        incoming, capacity_chars=s.max_history_chars,
        trigger_pct=s.context_compact_trigger_pct, target_pct=s.context_compact_target_pct,
    )
    tables = TableArtifactStore(s.table_artifacts_dir)
    before = None if slash else tables.latest()
    if chat_state["revision"] == 0 and before is not None and before.title == "Подобранные облигации":
        focus.table_id = focus.selection_id = before.artifact_id
    basket_before = None if slash else _baskets(c).get()
    order_before = None if slash else _orders(c).get()
    events: list[dict] = []
    stage_starts: dict[str, float] = {}
    stage_finishes: dict[str, float] = {}
    first_event_at = None

    def on_event(event: dict):
        nonlocal first_event_at
        now = time.perf_counter()
        if first_event_at is None:
            first_event_at = now
        stage = _CHAT_TIMED_TOOLS.get(event.get("tool"))
        if stage:
            stage_starts.setdefault(stage, now)
            stage_finishes[stage] = now
        events.append(event)
        if update:
            update({"type": "status", "text": _public_progress(event)})

    def on_text(text: str):
        if update:
            update({"type": "text", "text": humanize_agent_response(text)})
    failed = False
    forced_suggestion: str | None = None
    instruction: dict | None = None
    rebalance: dict | None = None
    agent = None
    try:
        if slash:
            if command in COMMANDS and s.sandbox_account_id:
                require_production_owner(c)
                c.owned_account(s.sandbox_account_id)
            if update and command in COMMANDS:
                update({"type": "status", "text": COMMANDS[command]})
            answer = await portfolio_command(s, command)
        elif previous_sale_error:
            answer = previous_sale_error
        else:
            kwargs = {"event_sink": on_event}
            if update:
                kwargs["text_sink"] = on_text
            agent = BondAgent(s)
            agent.chat_focus = replace(focus)
            attachments = [m["attachment"] for m in stored.get("messages", []) if m.get("attachment")]
            if attachments:
                agent.chat_documents = ChatDocuments(s, attachments)
            answer = await agent.respond([dict(m) for m in conversation], **kwargs)
            forced_suggestion = agent.last_suggestion
            instruction = agent.last_instruction
            rebalance = getattr(agent, "last_rebalance", None)
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("Chat generation failed: %s", safe_error_message(_root(exc), s.t_invest_token, s.openrouter_api_key))
        answer, failed = _friendly_error(exc), True
        if slash and isinstance(exc, HTTPException) and exc.status_code == 403:
            answer = "У вас нет доступа к выбранному счёту. Проверьте выбор счёта в профиле."
    if agent is not None and not failed:
        focus = agent.chat_focus
    generated_at = time.perf_counter()
    referenced_table = getattr(agent, "reply_table", None)
    after = None if slash else referenced_table or tables.latest()
    table = None
    if after is not None and (referenced_table is not None or before is None or after.artifact_id != before.artifact_id):
        if not failed and referenced_table is None:
            focus.table_id = after.artifact_id
            if after.title == "Подобранные облигации":
                focus.selection_id = after.artifact_id
        brands = None
        if after.instrument_ids and len(after.instrument_ids) == len(after.rows):
            brands = await brands_for(s, after.instrument_ids, timeout=_CHAT_BRANDS_TIMEOUT)
        table = {"id": after.artifact_id, "title": after.title, "columns": after.columns, "rows": after.rows,
                 "brands": brands if brands and any(brands) else None,
                 # Идентификаторы бумаг по строкам: из таблицы можно открыть карточку облигации.
                 "instrument_ids": after.instrument_ids if after.instrument_ids and len(after.instrument_ids) == len(after.rows) else None,
                 "notes": humanize_agent_response(after.notes) if after.notes else None,
                 "csv": after.csv_path.read_text("utf-8-sig") if after.csv_path.exists() else None,
                 "markdown": after.markdown_path.read_text("utf-8") if after.markdown_path.exists() else None,
                 "csv_name": after.csv_path.name, "markdown_name": after.markdown_path.name}
    basket_after = None if slash else _baskets(c).get()
    basket = None
    # Новая корзина или та же, но с другим статусом (например, клиент написал «отмени»).
    if basket_after is not None and (basket_before is None or basket_after.request_id != basket_before.request_id
                                     or basket_after.status != basket_before.status):
        if await attach_basket_brands(s, basket_after):
            _baskets(c).save(basket_after, "basket_brands")
        basket = basket_after.model_dump(mode="json")
    order = None if slash else _orders(c).get()
    if not failed:
        if rebalance and rebalance["account_id"] == focus.account_id:
            focus.remember_draft("plan", rebalance["event"]["id"])
        elif focus.matches(order) and (order_before is None or order.request_id != order_before.request_id):
            focus.remember_draft("order", order.request_id)
        elif focus.matches(basket_after) and (basket_before is None or basket_after.request_id != basket_before.request_id):
            focus.remember_draft("basket", basket_after.request_id)
    closed_plans = getattr(agent, "closed_plans", [])
    if closed_plans and rebalance is None:
        closed = next((event for event in closed_plans if event["id"] == focus.draft_id), closed_plans[0])
        rebalance = {"account_id": focus.account_id, "event": closed}
    if (not focus.matches(order) or
            (order_before is not None and order_before.request_id == order.request_id
             and order_before.status == order.status and getattr(agent, "reply_order_id", None) != order.request_id)):
        order = None
    if not focus.matches(basket_after):
        basket = None
    if previous_sale_error or getattr(agent, "requested_sale", False) or rebalance is not None:
        # Send revoked artifacts so clients can update visible confirmation buttons.
        if (order is None or order.status != "cancelled" or order_before is None
                or order_before.status != "pending" or order_before.request_id != order.request_id):
            order = None
        if not basket or basket["status"] != "cancelled":
            basket = None
    context = [*conversation, {"role": "assistant", "content": answer}]
    context, compacted_after = auto_compact_conversation(
        context, capacity_chars=s.max_history_chars,
        trigger_pct=s.context_compact_trigger_pct, target_pct=s.context_compact_target_pct,
    )
    history = [*conversation, {"role": "assistant", "content": answer, "tool_events": events, "table_artifact": table}]
    result = {
        "reply": humanize_agent_response(answer),
        "failed": failed,
        "events": events,
        "table": table,
        "order": _order_json(order),
        "basket": basket,
        # Поручение, понятое из сообщения: клиент сохраняет его кнопкой в карточке.
        "instruction": instruction,
        "rebalance": rebalance,
        "context": context,
        "meter": _context_meter(context, s, compacted or compacted_after),
        # Подсказку показываем, только когда у шага есть конкретное продолжение («Купи все», «Собери из A-»).
        "suggestion": forced_suggestion or "",
    }

    # Validate before persistence as well as at the HTTP/SSE boundary.
    result = wire.ChatReply.model_validate(result).model_dump(mode="json", exclude_unset=True)
    assembled_at = time.perf_counter()
    if rebalance:
        for message in stored.get("messages", []):
            prior = message.get("rebalance")
            if prior and prior.get("account_id") == s.sandbox_account_id:
                event = _monitor(c).get(s.sandbox_account_id, prior["event"]["id"])
                if event:
                    c.store.update_chat_rebalance(c.user.user_id, s.sandbox_account_id, event.public(), remember=False)
    for event in closed_plans:
        c.store.update_chat_rebalance(c.user.user_id, s.sandbox_account_id, event, remember=False)
    c.store.append_chat(c.user.user_id, body.messages[-1].content, result, context, focus=asdict(focus))
    finished_at = time.perf_counter()
    _chat_timing_logger.info("Chat timing %s", json.dumps({
        "total_ms": round((finished_at - started) * 1000),
        "first_stage_ms": round((first_event_at - started) * 1000) if first_event_at is not None else None,
        "generation_ms": round((generated_at - started) * 1000),
        **{f"{stage}_ms": round((stage_finishes[stage] - began) * 1000) for stage, began in stage_starts.items()},
        "assemble_ms": round((assembled_at - generated_at) * 1000),
        "persist_ms": round((finished_at - assembled_at) * 1000),
        "steps": len(events),
        "failed": failed,
    }))
    if update:
        update({"type": "text", "text": result["reply"]})
    return result


@app.get("/v1/chat/suggestion", response_model=wire.Suggestion, response_model_exclude_unset=True)
def chat_suggestion(c: Ctx = Depends(ctx)) -> dict:
    order = _orders(c).get()
    return {"suggestion": ""}


# ---------- заявка ----------

def _orders(c: Ctx) -> OrderProposalStore:
    return OrderProposalStore(c.settings.order_proposal_path, c.settings.order_audit_path)


@app.get("/v1/order", response_model=wire.OrderWrap, response_model_exclude_unset=True)
def get_order(c: Ctx = Depends(ctx)) -> dict:
    return {"order": _order_json(_orders(c).get())}


class OrderAction(BaseModel):
    request_id: str


def _current(c: Ctx, request_id: str) -> SandboxBuyOrder:
    order = _orders(c).get()
    if order is None or order.request_id != request_id:
        raise HTTPException(409, "Предложение заявки изменилось или больше не существует")
    current_environment = "sandbox" if c.settings.is_sandbox else "production"
    if order.environment != current_environment:
        raise HTTPException(409, "Заявка подготовлена в другом торговом режиме")
    return order


@app.post("/v1/order/estimate", response_model=wire.Estimate, response_model_exclude_unset=True)
async def order_estimate(body: OrderAction, c: Ctx = Depends(ctx)) -> dict:
    require_production_owner(c)
    order = _current(c, body.request_id)
    if not c.settings.is_sandbox:
        c.owned_account(order.account_id)
    try:
        raw = await estimate_order(c.settings, order)
        return {"estimate": {k: mcp_data(v) if isinstance(v, dict) else v for k, v in raw.items()}}
    except Exception as exc:  # noqa: BLE001
        from bond_agent.order_identity import OrderIdentityError
        root = _root(exc)
        logging.getLogger(__name__).warning("Order estimate failed: %s", safe_error_message(root, c.settings.t_invest_token, c.settings.openrouter_api_key))
        if isinstance(root, OrderIdentityError):
            message = str(root)
        elif "instrument not found" in str(root).lower():
            message = "Не удалось найти выпуск по реквизитам заявки. Пересоздайте заявку по данным счёта."
        elif isinstance(root, ValueError) and str(root).startswith(("Доступно к продаже", "Не удалось получить номинал")):
            message = str(root)
        else:
            message = "Не удалось проверить цену и доступное количество. Попробуйте ещё раз немного позже. Заявка не отправлена."
        raise HTTPException(502, message) from exc


@app.post("/v1/order/confirm", response_model=wire.OrderWrap, response_model_exclude_unset=True)
async def order_confirm(body: OrderAction, c: Ctx = Depends(ctx)) -> dict:
    require_production_owner(c)
    store = _orders(c)
    order = _current(c, body.request_id)
    if not c.settings.is_sandbox:
        c.owned_account(order.account_id)
    if order.status not in {"pending", "failed"}:
        raise HTTPException(409, f"Заявку нельзя отправить из статуса {order.status}")
    claimed = store.transition(order.request_id, "submitting")
    try:
        result = await submit_confirmed_order(c.settings, claimed)
    except Exception as exc:  # noqa: BLE001
        root = _root(exc)
        # Отказ брокера — короткой причиной по-русски; полный ответ остаётся в логе.
        logging.getLogger(__name__).warning("Order confirm failed: %s", safe_error_message(
            root, c.settings.t_invest_token, c.settings.openrouter_api_key))
        message = (friendly_trade_error(root) if isinstance(root, TradeRejected)
                   else safe_error_message(root, c.settings.t_invest_token, c.settings.openrouter_api_key))
        failed = store.transition(order.request_id, "failed", {"error": message})
        return {"order": _order_json(failed), "error": message}
    return {"order": _order_json(store.transition(order.request_id, "submitted", result))}


@app.post("/v1/order/cancel", response_model=wire.OrderWrap, response_model_exclude_unset=True)
def order_cancel(body: OrderAction, c: Ctx = Depends(ctx)) -> dict:
    order = _current(c, body.request_id)
    try:
        return {"order": _order_json(_orders(c).transition(order.request_id, "cancelled"))}
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc




@app.get("/v1/portfolio/reminders", response_model=wire.Reminders, response_model_exclude_unset=True)
async def portfolio_reminders_endpoint(c: Ctx = Depends(ctx)) -> dict:
    """Ближайшие оферты и погашения по бумагам на выбранном счёте."""
    require_account(c)
    try:
        async with TInvestMCPGateway(c.settings.t_invest_mcp_url, c.settings.t_invest_token,
                                     c.settings.sandbox_account_id) as gateway:
            return {"reminders": await portfolio_reminders(gateway)}
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc


# ---------- корзина: портфель от агента ----------

def _baskets(c: Ctx) -> BasketStore:
    return BasketStore(c.settings.basket_path, c.settings.order_audit_path)


class BasketAction(BaseModel):
    request_id: str
    confirm: bool = False


def _current_basket(c: Ctx, request_id: str) -> Basket:
    basket = _baskets(c).get()
    if basket is None or basket.request_id != request_id:
        raise HTTPException(409, "Портфель изменился или больше не существует")
    return basket


@app.get("/v1/basket", response_model=wire.BasketWrap, response_model_exclude_unset=True)
async def get_basket(c: Ctx = Depends(ctx)) -> dict:
    basket = _baskets(c).get()
    # Корзины, сохранённые до появления логотипов, дополняем при чтении.
    if basket is not None and await attach_basket_brands(c.settings, basket):
        _baskets(c).save(basket, "basket_brands")
    return {"basket": basket.model_dump(mode="json") if basket else None}


class PortfolioBuild(BaseModel):
    amount_rub: float | None = Field(default=None, gt=0, le=1_000_000_000)
    # Конструктор на экране сборки. Срок размещения денег: бумаги гасятся не позже него и не позже горизонта профиля.
    term_months: int | None = Field(default=None, ge=12, le=360)
    # Что важнее в рамке профиля: «reliable» — больше ОФЗ и высокий рейтинг, «yield» — меньше ОФЗ и выше доходность.
    yield_priority: Literal["reliable", "profile", "yield"] | None = None
    # Бегунок доходности: к этой доходности к погашению сборка подбирает долю ОФЗ и порядок компаний.
    # Диапазон отдаёт GET /v1/portfolio/constructor; цель вне него даёт ближайший портфель.
    target_yield_pct: float | None = Field(default=None, gt=0, le=100)


async def _portfolio_timing(request: Request):
    started = time.perf_counter()
    phases = {}
    try:
        yield phases
    finally:
        logging.getLogger("uvicorn.error.tbonds.portfolio").info(
            "Portfolio timing path=%s elapsed_ms=%d phases=%s", request.url.path,
            round((time.perf_counter() - started) * 1000), phases,
        )


@app.get("/v1/portfolio/constructor", response_model=wire.PortfolioConstructor, response_model_exclude_unset=True)
async def portfolio_constructor(term_months: int | None = Query(default=None, ge=12, le=360),
                                amount_rub: float | None = Query(default=None, gt=0, le=1_000_000_000),
                                c: Ctx = Depends(ctx), timing: dict = Depends(_portfolio_timing)) -> dict:
    """Диапазоны бегунков конструктора: срок профиля и доходность, достижимая в его рамке на этот срок и сумму.

    Раскладывает по лотам те же бумаги, что и сборка, без стакана и без корзины. Заявок и записей не создаёт.
    """
    from bond_agent.knowledge_tools import KnowledgeTools
    from bond_agent.monitor import read_account
    from bond_agent.portfolio_builder import _rub, _term_text, build_portfolio, free_rubles, setup_criteria

    account_id = require_account(c)
    declaration = DeclarationStore(c.settings.declaration_path).get()
    if declaration is None or not declaration.confirmed:
        raise HTTPException(409, "Сначала заполните и подтвердите инвестиционный профиль")
    term = min(term_months or declaration.horizon_months, declaration.horizon_months)

    def limits(found: dict[str, float]) -> tuple[list[dict[str, str]], str]:
        """Что держит максимум доходности: рамка профиля и счёт, строками «что — сколько», и что с этим делать."""
        rows = [{"label": "Рейтинг бумаг", "value": f"не ниже {declaration.min_rating}"},
                {"label": "Срок", "value": f"до {_term_text(term / 12)}"}]
        if declaration.max_gov_share_pct <= 0:
            rows.append({"label": "ОФЗ", "value": "не покупаем"})
        elif declaration.min_gov_share_pct > 0:
            rows.append({"label": "ОФЗ", "value": f"не меньше {declaration.min_gov_share_pct:g}%"})
        companies, blocked = int(found.get("companies", 0)), int(found.get("blocked", 0))
        if "cap_rub" in found:
            rows.append({"label": "На одну компанию", "value": f"до {_rub(Decimal(str(found['cap_rub'])))}"})
            if found.get("price_blocked"):
                rows.append({"label": "Компании вне лимита по цене лота", "value": str(int(found["price_blocked"]))})
            elif blocked:
                rows.append({"label": "Компаний не проходит", "value": f"{blocked} из {companies}"})
        # Лимит на компанию отсёк не меньше половины подходящих — максимум держит он, иначе порог рейтинга.
        if found.get("price_blocked") or (blocked and blocked * 2 >= companies):
            return rows, "Чтобы поднять максимум, увеличьте лимит на одну компанию в профиле или пополните счёт."
        return rows, "Доходность выше дают только бумаги с рейтингом ниже вашего профиля."
    key = (declaration.updated_at.isoformat(), term, amount_rub)

    async def count() -> dict:
        result: dict[str, Any] = {"horizon_months": declaration.horizon_months, "term_months": term}
        found: dict[str, float] = {}
        try:
            started = time.perf_counter()
            async with contextlib.AsyncExitStack() as connections:
                # The read-only range needs two independent sources. Keep the MCP
                # lease in this task and cancel the sibling read if either fails.
                async with asyncio.TaskGroup() as reads:
                    account_read = reads.create_task(read_account(c.settings, account_id))
                    gateway = await connections.enter_async_context(TInvestMCPGateway(
                        c.settings.t_invest_mcp_url, c.settings.t_invest_token, account_id))
                    cash = await free_rubles(gateway)
                account = account_read.result()
                timing["account_ms"] = round((time.perf_counter() - started) * 1000)
                started = time.perf_counter()
                text, _basket, _table, _hint = await build_portfolio(
                    gateway=gateway, knowledge=KnowledgeTools(_rag(c), c.settings.documents_dir), account_id=account_id,
                    criteria=setup_criteria(declaration, cash, amount_rub, term), event_sink=None, declaration=declaration,
                    allow_closed=True, held_by_issuer=account.held_by_issuer() if account.complete else None,
                    account_total=account.total if account.complete else None, purchase_settings=c.settings,
                    yield_range=found, free_cash=cash,
                )
                timing["selection_ms"] = round((time.perf_counter() - started) * 1000)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise c.error(exc) from exc
        if "min" in found:
            rows, hint = limits(found)
            result.update(yield_min_pct=found["min"], yield_max_pct=found["max"], yield_profile_pct=found["profile"],
                          limits=rows, limits_hint=hint)
        elif text:
            result["note"] = humanize_agent_response(text)
        elif found.get("companies") and found.get("blocked") == found.get("companies"):
            result["note"] = ("Ни одна подходящая компания не проходит по лимиту на одну компанию. "
                              "Увеличьте лимит в профиле или пополните счёт.")
        return result

    return await previews.get(account_scope(c.settings, account_id), key, count, timing)


@app.post("/v1/portfolio/build", response_model=wire.Build, response_model_exclude_unset=True)
async def portfolio_build(body: PortfolioBuild, c: Ctx = Depends(ctx), timing: dict = Depends(_portfolio_timing)) -> dict:
    """Портфель по правилам клиента: шаг «собрал» после настройки. Считает код, модель не участвует."""
    from bond_agent.knowledge_tools import KnowledgeTools
    from bond_agent.monitor import read_account
    from bond_agent.portfolio_builder import build_portfolio, free_rubles, setup_criteria

    account_id = require_account(c)
    declaration = DeclarationStore(c.settings.declaration_path).get()
    if declaration is None or not declaration.confirmed:
        raise HTTPException(409, "Сначала заполните и подтвердите инвестиционный профиль")
    try:
        started = time.perf_counter()
        account = await read_account(c.settings, account_id)
        if not account.complete:
            raise HTTPException(409, "Не удалось проверить весь счёт и лимиты эмитентов. Повторите после обновления счёта.")
        async with TInvestMCPGateway(c.settings.t_invest_mcp_url, c.settings.t_invest_token, account_id) as gateway:
            cash = await free_rubles(gateway)
            timing["account_ms"] = round((time.perf_counter() - started) * 1000)
            if cash > 0 and account.total <= 0:
                raise HTTPException(409, "Стоимость счёта не подтверждена. Повторите после обновления счёта.")
            started = time.perf_counter()
            closed: set[str] = set()
            text, basket, _table, _hint = await build_portfolio(
                gateway=gateway, knowledge=KnowledgeTools(_rag(c), c.settings.documents_dir), account_id=account_id,
                criteria=setup_criteria(declaration, cash, body.amount_rub, body.term_months, body.yield_priority,
                                        body.target_yield_pct),
                event_sink=None, declaration=declaration,
                allow_closed=True, held_by_issuer=account.held_by_issuer(), account_total=account.total,
                held_issues=account.held_issues(), purchase_settings=c.settings, free_cash=cash, closed_legs=closed,
            )
            timing["selection_ms"] = round((time.perf_counter() - started) * 1000)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc
    if basket is not None:
        latest = DeclarationStore(c.settings.declaration_path).get()
        if latest is None or latest.updated_at != basket.profile_revision:
            raise HTTPException(409, "Профиль изменился во время расчёта. Соберите портфель заново.")
        from bond_agent.basket import prepare_execution
        from bond_agent.buy_policy import apply_buy_policy
        await apply_buy_policy(c.settings, basket, latest)
        text += prepare_execution(basket, sandbox=c.settings.is_sandbox)
        await attach_basket_brands(c.settings, basket)
        try:
            _baskets(c).save(basket, "basket_created")
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    return {"reply": humanize_agent_response(text), "cash": float(cash),
            # Биржа закрыта: портфель показываем, покупку откладываем до торговых часов.
            "market_closed": bool(basket and closed and len(closed) == len(basket.legs)),
            "basket": basket.model_dump(mode="json") if basket else None}


@app.post("/v1/basket/confirm", response_model=wire.BasketWrap, response_model_exclude_unset=True)
async def basket_confirm(body: BasketAction, c: Ctx = Depends(ctx)) -> dict:
    """Клиент подтвердил портфель: отправляем по одной заявке на каждый выпуск."""
    if not body.confirm:
        raise HTTPException(400, "Нужно явное подтверждение клиента")
    require_production_owner(c)
    store = _baskets(c)
    basket = _current_basket(c, body.request_id)
    if basket.status not in {"pending", "partial", "failed"}:
        raise HTTPException(409, f"Портфель нельзя отправить из статуса {basket.status}")
    current_environment = "sandbox" if c.settings.is_sandbox else "production"
    if basket.environment != current_environment:
        raise HTTPException(409, "Портфель подготовлен в другом торговом режиме")
    if basket.account_id != c.settings.sandbox_account_id:
        raise HTTPException(409, "Портфель собран для другого счёта")
    if not c.settings.is_sandbox:
        c.owned_account(basket.account_id)
        if basket.order_type is None:
            # Тип заявки фиксируется до того, как клиент видит карточку. Старую корзину без него не отправляем.
            raise HTTPException(409, "Подготовьте портфель заново и подтвердите его")
    if basket.status in {"partial", "failed"}:
        # Повтор: брокер мог принять заявку, но ответить ошибкой. Что уже есть на счёте, второй раз не отправляем.
        found_any = False
        try:
            for leg in basket.legs:
                if leg.status == "failed":
                    found = await reconcile_leg(c.settings, basket, leg)
                    if found is not None:
                        leg.status, leg.message, leg.order_id, found_any = "submitted", None, found or None, True
        except ReconcileError as exc:
            raise HTTPException(502, str(exc)) from exc
        if found_any:
            if all(leg.status == "submitted" for leg in basket.legs):
                basket.status = "submitted"
            try:
                basket = store.save(basket, "basket_reconciled")
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            if basket.status == "submitted":
                await _drop_spent_proposals(c, basket.account_id)
                return {"basket": basket.model_dump(mode="json")}
    profiles = DeclarationStore(c.settings.declaration_path)
    profile = profiles.get()
    revision = profile.updated_at if profile else None
    if basket.profile_revision != revision or (basket.strict_profile and (profile is None or not profile.confirmed)):
        raise HTTPException(409, "Инвестиционный профиль изменился. Соберите и подтвердите новую корзину.")
    if profile is not None and profile.max_gov_share_pct == 0 and any(
        leg.name.casefold().startswith("офз") or leg.instrument_id.upper().startswith("SU") for leg in basket.legs
    ):
        raise HTTPException(409, "В вашем профиле включено «Без ОФЗ». Соберите новую корзину.")
    if basket.strict_profile:
        from bond_agent.monitor import read_account
        from bond_agent.portfolio_builder import CASH_RESERVE, _issuer, free_rubles

        try:
            account = await read_account(c.settings, basket.account_id)
            async with TInvestMCPGateway(c.settings.t_invest_mcp_url, c.settings.t_invest_token, basket.account_id) as gateway:
                cash = await free_rubles(gateway)
        except Exception as exc:
            raise HTTPException(502, "Не удалось проверить деньги и позиции перед покупкой. Повторите проверку.") from exc
        pending = [leg for leg in basket.legs if leg.status != "submitted"]
        if (not account.complete or account.total <= 0
                or sum(Decimal(str(leg.amount_rub)) for leg in pending) > cash * (1 - CASH_RESERVE)):
            raise HTTPException(409, "Доступные деньги или позиции изменились. Соберите портфель заново.")
        exposures = account.held_by_issuer()
        cap = account.total * Decimal(str(profile.max_issuer_share_pct)) / 100
        for leg in pending:
            issuer = _issuer(leg.name).lower()
            if issuer == "офз" or profile.max_issuer_share_pct >= 100:
                continue
            exposures[issuer] = exposures.get(issuer, Decimal(0)) + Decimal(str(leg.amount_rub))
            if exposures[issuer] > cap:
                raise HTTPException(409, "Изменился доступный лимит эмитента. Соберите портфель заново.")
        latest = profiles.get()
        if latest is None or latest.updated_at != revision:
            raise HTTPException(409, "Инвестиционный профиль изменился. Соберите и подтвердите новую корзину.")
    try:
        basket = store.transition(body.request_id, "submitting", "basket_confirmed")
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    deadline = time.monotonic() + RETRY_BUDGET_S
    for leg in basket.legs:
        if leg.status == "submitted":
            continue
        try:
            order = SandboxBuyOrder(
                account_id=basket.account_id, instrument_id=leg.instrument_id, instrument_name=leg.name,
                quantity=leg.lots, environment=current_environment, order_type="ORDER_TYPE_MARKET",
                rationale=basket.title[:1000], status="submitting",
            )
            if basket.price_policy == "week_vwap":
                # Клиент выбрал лимитные заявки: цена посчитана при сборке и показана ему до подтверждения.
                if not leg.limit_price_pct or leg.limit_price_pct <= 0:
                    raise PermissionError("Лимитная цена не рассчитана. Соберите портфель заново.")
                order = order.model_copy(update={"order_type": "ORDER_TYPE_LIMIT", "price": Decimal(str(leg.limit_price_pct)),
                                                 "price_type": "PRICE_TYPE_POINT"})
            result = await submit_leg(c.settings, basket, leg, order, submit_confirmed_order, deadline=deadline)
            leg.status, leg.message = "submitted", None
            leg.order_id = exchange_order_id(result) or None
        except Exception as exc:  # noqa: BLE001
            leg.status = "failed"
            root = _root(exc)
            logging.getLogger(__name__).warning("Basket leg %s failed: %s", leg.instrument_id,
                                                safe_error_message(root, c.settings.t_invest_token, c.settings.openrouter_api_key))
            leg.message = str(root) if isinstance(root, ReconcileError) else friendly_trade_error(root)
            for secret in (c.settings.t_invest_token, c.settings.openrouter_api_key):
                if secret:
                    leg.message = leg.message.replace(secret, "[REDACTED]")
        store.save(basket, "basket_leg")
    sent = sum(leg.status == "submitted" for leg in basket.legs)
    basket.status = "submitted" if sent == len(basket.legs) else "partial" if sent else "failed"
    saved = store.save(basket, "basket_done")
    if sent:
        await _drop_spent_proposals(c, basket.account_id)
    return {"basket": saved.model_dump(mode="json")}


async def _drop_spent_proposals(c: Ctx, account_id: str) -> None:
    """Деньги ушли на портфель: прежнее предложение агента вложить их же в ленте больше не верно."""
    try:
        await asyncio.to_thread(_monitor(c).drop_spent, account_id)
    except Exception as exc:  # noqa: BLE001 — заявки уже отправлены, ответ клиенту важнее ленты
        logging.getLogger(__name__).warning("Spent proposals not cleared: %s", type(_root(exc)).__name__)


@app.post("/v1/basket/cancel", response_model=wire.BasketWrap, response_model_exclude_unset=True)
def basket_cancel(body: BasketAction, c: Ctx = Depends(ctx)) -> dict:
    try:
        basket = _baskets(c).transition(body.request_id, "cancelled", "basket_cancelled")
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"basket": basket.model_dump(mode="json")}


# ---------- лента агента: сверка счёта с профилем ----------

@app.get("/v1/bonds", response_model=wire.BondCatalog, response_model_exclude_unset=True)
async def bond_catalog_endpoint(c: Ctx = Depends(ctx)) -> dict:
    """Каталог раздела «Облигации»: выбор надёжных доходных выпусков и все ОФЗ и компании с рейтингом."""
    from bond_agent.bond_catalog import bond_catalog
    from bond_agent.knowledge_tools import KnowledgeTools

    try:
        return await bond_catalog(c.settings, KnowledgeTools(_rag(c), c.settings.documents_dir))
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc


@app.get("/v1/bonds/{instrument_id}/chart", response_model=wire.BondChart, response_model_exclude_unset=True)
async def bond_chart_endpoint(instrument_id: str = PathParam(pattern=r"^[A-Za-z0-9]+_[A-Za-z0-9]+$", max_length=64),
                              period: Literal["day", "week", "month", "6m", "year", "all"] = "6m",
                              c: Ctx = Depends(ctx)) -> dict:
    """График цены облигации в % номинала за период."""
    from bond_agent.bond_market import bond_chart

    try:
        return await bond_chart(c.settings, instrument_id, period)
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc


@app.get("/v1/bonds/{instrument_id}/orderbook", response_model=wire.BondOrderBook, response_model_exclude_unset=True)
async def bond_order_book_endpoint(instrument_id: str = PathParam(pattern=r"^[A-Za-z0-9]+_[A-Za-z0-9]+$", max_length=64),
                                   c: Ctx = Depends(ctx)) -> dict:
    """Стакан облигации: лучшие заявки на покупку и продажу."""
    from bond_agent.bond_market import bond_order_book

    try:
        return await bond_order_book(c.settings, instrument_id)
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc


@app.get("/v1/bonds/{instrument_id}", response_model=wire.BondCard, response_model_exclude_unset=True)
async def bond_card_endpoint(instrument_id: str = PathParam(pattern=r"^[A-Za-z0-9]+_[A-Za-z0-9]+$", max_length=64),
                             c: Ctx = Depends(ctx)) -> dict:
    """Карточка облигации: параметры выпуска, цена, доходность, купоны, оферта, рейтинг и позиция на счёте."""
    from bond_agent.bond_card import bond_card
    from bond_agent.knowledge_tools import KnowledgeTools

    if c.settings.sandbox_account_id:
        c.owned_account(c.settings.sandbox_account_id)
    try:
        return await bond_card(c.settings, instrument_id, KnowledgeTools(_rag(c), c.settings.documents_dir))
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc


@app.get("/v1/bond-news/chart/{ticker}", response_model=wire.BondNewsChart, response_model_exclude_unset=True)
async def bond_news_chart(ticker: str = PathParam(pattern=r"^[A-Za-z0-9]{3,30}$"), c: Ctx = Depends(ctx)) -> wire.BondNewsChart:
    from dataclasses import asdict
    from bond_agent.bond_news import portfolio_bonds
    from bond_agent.bond_news_chart import load_chart

    if c.settings.sandbox_account_id:
        c.owned_account(c.settings.sandbox_account_id)
    bonds, note = await portfolio_bonds(c.settings)
    bond = next((b for b in bonds if b.ticker == ticker), None)
    if bond is None:
        raise HTTPException(404, note or "Выберите облигацию из текущего портфеля в Пульсе")
    return wire.BondNewsChart.model_validate(asdict(await load_chart(c.settings, bond)))

@app.get("/v1/bond-news", response_model=wire.BondNewsFeed, response_model_exclude_unset=True)
async def bond_news_feed(c: Ctx = Depends(ctx)) -> wire.BondNewsFeed:
    from dataclasses import asdict
    from bond_agent.bond_news import bond_news

    if c.settings.sandbox_account_id:
        c.owned_account(c.settings.sandbox_account_id)
    feed = await bond_news(c.settings, index=_rag(c))
    return wire.BondNewsFeed.model_validate(asdict(feed))


MONITOR_START_DELAY = 45.0     # даём серверу подняться, прежде чем идти в T‑Invest
MONITOR_CHECK_TIMEOUT = 45.0   # сверка по запросу клиента: что не успело — доделает фоновая
MONITOR_ORDER_TIMEOUT = 60.0   # одна заявка события: дольше T‑Invest не ждём, клиент не должен висеть минутами


def _monitor(c: Ctx) -> MonitorStore:
    return MonitorStore(c.settings.monitor_path, c.settings.order_audit_path)


async def _monitor_quietly(settings: Settings, account_id: str) -> None:
    """Фоновая сверка одного счёта: ошибки только в журнал, наружу ничего не выходит."""
    try:
        await run_monitor(settings, account_id)
    except MonitorUnavailable:
        pass  # причина уже в журнале
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning(
            "Monitor run failed: %s", safe_error_message(_root(exc), settings.t_invest_token, settings.openrouter_api_key))


async def _monitor_all_users() -> None:
    base = base_settings()
    if not base.is_sandbox:
        return  # счёт для сверки читается через API песочницы
    pairs = await asyncio.to_thread(auth_store().users_with_selected_account)
    for user_id, account_id in pairs:
        settings = base.for_user(user_id).model_copy(update={"sandbox_account_id": account_id})
        await _monitor_quietly(settings, account_id)
    await _monitor_production_owner(base)


async def _monitor_production_owner(base: Settings) -> None:
    """Боевой счёт владельца сверяется по тому же расписанию, что и песочница.

    Сверка только читает счёт и обновляет ленту. Заявки по её предложениям уходят лишь после подтверждения владельца.
    """
    owner = base.production_owner_username.strip().lower()
    if not (base.allow_production_mcp and base.production_t_invest_token.strip() and owner):
        return
    found = await asyncio.to_thread(auth_store().production_owner_account, owner)
    if found is None:
        return
    user_id, account_id = found
    settings = base.for_user(user_id).model_copy(update={
        "t_invest_mcp_url": PRODUCTION_MCP_URL,
        "t_invest_token": base.production_t_invest_token.strip(),
        "sandbox_account_id": account_id,
    })
    await _monitor_quietly(settings, account_id)
    await _sync_proposal_pushes(base, settings, user_id, account_id, notify=True)


async def _sync_proposal_pushes(base: Settings, settings: Settings, user_id: str, account_id: str, *, notify: bool) -> None:
    """Ставит в очередь пуш о новых предложениях со сделками по боевому счёту владельца.

    Сделок не отправляет: пуш только зовёт владельца в приложение, где он подтверждает или отклоняет предложение.
    """
    owner = base.production_owner_username.strip().lower()
    if not (base.alert_worker_enabled and base.allow_production_mcp and base.production_t_invest_token.strip() and owner):
        return
    from bond_agent import proposal_push

    def work() -> int:
        events = list(MonitorStore(settings.monitor_path, settings.order_audit_path).open_events(account_id).values())
        return proposal_push.sync(AlertStore(auth_store()), user_id, account_id, owner, events, time.time(), notify=notify)

    try:
        await asyncio.to_thread(work)
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("Proposal push sync failed: %s", type(_root(exc)).__name__)


async def _monitor_loop() -> None:
    """Сверяет счета с профилями по расписанию. Один проход за раз, сбой прохода цикл не останавливает."""
    interval = base_settings().monitor_interval_minutes * 60
    if interval <= 0:
        return
    await asyncio.sleep(MONITOR_START_DELAY)
    while True:
        try:
            await _monitor_all_users()
        except Exception as exc:  # noqa: BLE001
            logging.getLogger(__name__).warning("Monitor pass failed: %s", type(_root(exc)).__name__)
        await asyncio.sleep(interval)


@app.get("/v1/agent/feed", response_model=wire.AgentFeed, response_model_exclude_unset=True)
def agent_feed(c: Ctx = Depends(ctx)) -> dict:
    """Лента агента по выбранному счёту: только чтение сохранённых событий."""
    return _combined_feed(c, c.owned_account(require_account(c)))


def _combined_feed(c: Ctx, account_id: str) -> dict:
    feed = _monitor(c).feed(account_id)
    from bond_agent.monitor_store import iso_utc
    mode = "sandbox" if c.settings.is_sandbox else "production"
    require_production_owner(c)
    alerts, checked = AlertStore(c.store).feed(c.user.user_id, account_id, mode)
    feed["events"] = sorted(alerts + feed["events"], key=lambda event: event["created_at"], reverse=True)[:50]
    if checked:
        feed["checked_at"] = max(feed["checked_at"] or "", iso_utc(datetime.fromtimestamp(checked, timezone.utc)))
    return feed


@app.get("/v1/agent/news-archive", response_model=wire.NewsArchive)
def agent_news_archive(c: Ctx = Depends(ctx)) -> wire.NewsArchive:
    """Архив раздела «Мониторинг»: публикации радара об эмитентах за 30 дней. К брокеру и счёту не обращается."""
    from bond_agent import news_radar

    return wire.NewsArchive.model_validate(news_radar.archive())


@app.get("/v1/agent/alerts/{event_id}", response_model=wire.AgentEventWrap)
def read_alert(event_id: str = PathParam(pattern=r"^[a-f0-9]{32}$"), c: Ctx = Depends(ctx)) -> dict:
    require_production_owner(c)
    mode = "sandbox" if c.settings.is_sandbox else "production"
    event = AlertStore(c.store).event(c.user.user_id, event_id, mode, c.settings.sandbox_account_id)
    if event is None:
        base = base_settings()
        owner = base.production_owner_username.strip().lower() if base.allow_production_mcp and base.production_t_invest_token.strip() else ""
        event = AlertStore(c.store).weekly_detail(c.user.user_id, event_id, owner)
        if event is None and mode == "production":
            # Пуш о предложении со сделками: отдаём само предложение, пока оно ждёт решения по выбранному счёту.
            from bond_agent import proposal_push
            account_id = c.settings.sandbox_account_id
            source = proposal_push.source_event(AlertStore(c.store), c.user.user_id, event_id, account_id, owner)
            proposal = _monitor(c).get(account_id, source) if source else None
            if proposal is not None and proposal.status == "new" and proposal.actions:
                event = proposal.public()
    if event is None:
        raise HTTPException(404, "Событие не найдено")
    return {"event": event}


@app.post("/v1/agent/check", response_model=wire.AgentFeed, response_model_exclude_unset=True)
async def agent_check(c: Ctx = Depends(ctx)) -> dict:
    """Сверить счёт с профилем сейчас. Считает код, модель не участвует."""
    require_production_owner(c)
    account_id = c.owned_account(require_account(c))
    try:
        await run_monitor(c.settings, account_id, timeout=MONITOR_CHECK_TIMEOUT)
    except MonitorUnavailable as exc:
        raise HTTPException(502, "Не удалось прочитать счёт. Попробуйте ещё раз немного позже.") from exc
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc
    if not c.settings.is_sandbox:
        # Владелец сам запросил сверку и видит предложения на экране: пуш о них уже не нужен.
        await _sync_proposal_pushes(base_settings(), c.settings, c.user.user_id, account_id, notify=False)
    return _combined_feed(c, account_id)


class EventConfirm(BaseModel):
    confirm: bool = False


@app.post("/v1/agent/events/{event_id}/confirm", response_model=wire.AgentEventWrap, response_model_exclude_unset=True)
async def agent_event_confirm(event_id: str, body: EventConfirm | None = None, c: Ctx = Depends(ctx)) -> dict:
    """Клиент подтвердил предложение агента: отправляем заявки события — сначала продажи, затем покупки."""
    require_production_owner(c)
    if body is None or not body.confirm:
        raise HTTPException(400, "Нужно явное подтверждение клиента")
    account_id = c.owned_account(require_account(c))
    store = _monitor(c)
    event = store.get(account_id, event_id)
    if event is None:
        raise HTTPException(404, "Событие не найдено")
    if event.status not in CONFIRMABLE or not event.actions:
        raise HTTPException(409, f"Событие нельзя подтвердить из статуса {event.status}")
    if not monitor_store.claim(event.id):
        raise HTTPException(409, "Заявки по этому событию уже отправляются")
    try:
        from bond_agent.rebalance import validate_rebalance, finish_rebalance
        try:
            await validate_rebalance(c.settings, event)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except Exception as exc:
            raise c.error(exc) from exc
        waiting = [a for a in event.actions if a.status != "submitted"]
        await _require_cash_for_buys(c, event, waiting)
        store.save_event(event, "monitor_confirmed")
        sell_failed = False
        since = datetime.now(timezone.utc)
        deadline = time.monotonic() + RETRY_BUDGET_S
        for action in sorted(waiting, key=lambda a: a.side != "sell"):
            if action.side == "buy" and sell_failed:
                # Продажа не прошла — покупку на эти деньги не отправляем, она ждёт повторного подтверждения.
                action.status, action.message = "pending", None
                continue
            try:
                order = SandboxBuyOrder(
                    account_id=account_id, instrument_id=action.instrument_id, instrument_name=action.name[:256],
                    quantity=action.lots,
                    direction="ORDER_DIRECTION_SELL" if action.side == "sell" else "ORDER_DIRECTION_BUY",
                    order_type="ORDER_TYPE_MARKET", rationale=event.title[:1000], status="submitting",
                    environment="sandbox" if c.settings.is_sandbox else "production",
                )
                if event.subject == "sale_all":
                    if action.side != "sell" or action.limit_price_pct is None:
                        raise ValueError("План продажи не содержит подтверждённой лимитной цены. Подготовьте новый план.")
                    order = order.model_copy(update={"order_type": "ORDER_TYPE_LIMIT", "price": action.limit_price_pct, "price_type": "PRICE_TYPE_POINT"})
                elif action.limit_price_pct is not None:
                    # Rebalancing freezes the bid/ask limit before showing the plan,
                    # including in the sandbox. Never silently reprice after consent.
                    order = order.model_copy(update={"order_type": "ORDER_TYPE_LIMIT", "price": action.limit_price_pct, "price_type": "PRICE_TYPE_POINT"})
                result = await submit_with_retries(
                    c.settings, order, lambda s, o: asyncio.wait_for(submit_confirmed_order(s, o), MONITOR_ORDER_TIMEOUT),
                    lambda a=action: reconcile_order(c.settings, account_id, a.instrument_id, since, a.side),
                    deadline=deadline)
                action.status, action.message = "submitted", None
                action.order_id = exchange_order_id(result) or None
            except Exception as exc:  # noqa: BLE001
                root = _root(exc)
                logging.getLogger(__name__).warning(
                    "Monitor action %s failed: %s", action.instrument_id,
                    safe_error_message(root, c.settings.t_invest_token, c.settings.openrouter_api_key))
                action.status = "failed"
                # Ответа нет — заявка могла и уйти: прежде чем повторять, клиенту стоит посмотреть активные заявки.
                action.message = ("T‑Invest не ответил вовремя. Проверьте активные заявки, прежде чем повторять."
                                  if isinstance(root, (TimeoutError, ReconcileError)) else friendly_trade_error(root))
                for secret in (c.settings.t_invest_token, c.settings.openrouter_api_key):
                    if secret:
                        action.message = action.message.replace(secret, "[REDACTED]")
                sell_failed = sell_failed or action.side == "sell"
            store.save_event(event, "monitor_action")
        sent = sum(a.status == "submitted" for a in event.actions)
        event.status = "confirmed" if sent == len(event.actions) else "partial" if sent else "failed"
        await finish_rebalance(c.settings, event)
        public = store.save_event(event, "monitor_done").public()
        c.store.update_chat_rebalance(c.user.user_id, account_id, public)
        return {"event": public}
    finally:
        monitor_store.release(event.id)


async def _require_cash_for_buys(c: Ctx, event, waiting) -> None:
    """Покупки без продаж в том же предложении платятся свободными деньгами: проверяем, что они ещё есть.

    Предложение могло устареть: деньги ушли в собранный портфель или под лимитные заявки. Тогда второй раз
    их не тратим — счёт ушёл бы в минус.
    """
    if event.kind == "rebalance" or any(a.side == "sell" for a in event.actions):
        return  # покупку оплачивает продажа из того же предложения
    need = sum((Decimal(str(a.amount_rub)) for a in waiting if a.side == "buy"), Decimal(0))
    if need <= 0:
        return
    from bond_agent.monitor import _reserved_by_basket
    from bond_agent.portfolio_view import spendable_rubles

    try:
        free = await spendable_rubles(c.settings, event.account_id) - _reserved_by_basket(c.settings, event.account_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, "Не удалось проверить свободные деньги на счёте. Попробуйте ещё раз.") from exc
    if free < need * Decimal("1.0015"):
        raise HTTPException(409, "Свободных денег стало меньше, чем в предложении: часть уже вложена. Обновите проверку счёта.")


@app.post("/v1/agent/events/{event_id}/dismiss", response_model=wire.AgentEventWrap, response_model_exclude_unset=True)
def agent_event_dismiss(event_id: str, c: Ctx = Depends(ctx)) -> dict:
    """Клиент отклонил событие: из ленты оно уходит и неделю не появляется снова."""
    store = _monitor(c)
    account_id = c.owned_account(require_account(c))
    require_production_owner(c)
    mode = "sandbox" if c.settings.is_sandbox else "production"
    if alert := AlertStore(c.store).dismiss(c.user.user_id, account_id, event_id, mode):
        return {"event": alert}
    event = store.get(account_id, event_id)
    if event is None:
        raise HTTPException(404, "Событие не найдено")
    if monitor_store.in_flight(event.id):
        raise HTTPException(409, "Заявки по этому событию уже отправляются")
    event.status = "dismissed"
    public = store.save_event(event, "monitor_dismissed").public()
    c.store.update_chat_rebalance(c.user.user_id, event.account_id, public)
    return {"event": public}


@app.get("/v1/order/instruments", response_model=wire.OrderInstruments)
async def order_instruments(query: str = Query(min_length=2, max_length=100), c: Ctx = Depends(ctx)) -> dict:
    """Read-only bond search; exchange identifiers are selected, never typed by the client."""
    from bond_agent.order_form import search
    require_production_owner(c)
    c.owned_account(require_account(c))
    try:
        return {"instruments": await search(c.settings, query.strip())}
    except Exception as exc:
        raise c.error(exc) from exc


@app.get("/v1/order/form", response_model=wire.OrderForm)
async def order_form(instrument_id: str = Query(min_length=3, max_length=128),
                     direction: Literal["ORDER_DIRECTION_BUY", "ORDER_DIRECTION_SELL"] = "ORDER_DIRECTION_BUY",
                     c: Ctx = Depends(ctx)) -> dict:
    from bond_agent.order_form import form
    require_production_owner(c)
    c.owned_account(require_account(c))
    try:
        return await form(c.settings, instrument_id, direction)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise c.error(exc) from exc


ORDER_MODE_NAMES = {"ORDER_TYPE_LIMIT": "Лимитная", "ORDER_TYPE_BESTPRICE": "Лучшая цена", "ORDER_TYPE_MARKET": "Рыночная"}


class ManualOrder(BaseModel):
    instrument_id: str = ""
    instrument_name: str = ""
    quantity: int = 1
    direction: Literal["ORDER_DIRECTION_BUY", "ORDER_DIRECTION_SELL"] = "ORDER_DIRECTION_BUY"
    order_type: Literal["ORDER_TYPE_LIMIT", "ORDER_TYPE_BESTPRICE", "ORDER_TYPE_MARKET"] = "ORDER_TYPE_LIMIT"
    price: str | None = None
    price_type: Literal["PRICE_TYPE_POINT", "PRICE_TYPE_CURRENCY"] = "PRICE_TYPE_POINT"
    time_in_force: Literal["TIME_IN_FORCE_DAY", "TIME_IN_FORCE_FILL_AND_KILL", "TIME_IN_FORCE_FILL_OR_KILL"] = "TIME_IN_FORCE_DAY"
    rationale: str = ""


@app.post("/v1/order/manual", response_model=wire.OrderWrap, response_model_exclude_unset=True)
def order_manual(body: ManualOrder, c: Ctx = Depends(ctx)) -> dict:
    """Ручная заявка из центра заявок. Она тоже уходит только после подтверждения."""
    require_production_owner(c)
    payload: dict[str, Any] = {
        "account_id": require_account(c),
        "instrument_id": body.instrument_id.strip(),
        "instrument_name": body.instrument_name.strip() or "Облигация",
        "quantity": body.quantity,
        "environment": "sandbox" if c.settings.is_sandbox else "production",
        "direction": body.direction,
        "order_type": body.order_type,
        "price_type": body.price_type,
        "time_in_force": body.time_in_force,
        "rationale": body.rationale.strip() or "Заявка подготовлена вручную",
    }
    if body.order_type == "ORDER_TYPE_LIMIT" and body.price is not None:
        payload["price"] = body.price.strip().replace(",", ".")
    try:
        order = _orders(c).save_pending(payload)
    except ValueError as exc:  # pydantic ValidationError тоже ValueError
        raise HTTPException(422, order_validation_message(exc)) from exc
    return {"order": _order_json(order)}


def _price_value(value: object) -> str:
    if isinstance(value, dict):
        if "units" in value or "nano" in value:
            return str(money_to_rubles(value))
        for key in ("value", "units", "amount"):
            if value.get(key) is not None:
                return str(value[key])
    return "" if value is None else str(value)


def _active_summary(row: dict) -> dict:
    return {
        "id": str(row.get("orderId") or row.get("order_id") or ""),
        "instrument": str(row.get("instrumentName") or row.get("name") or row.get("instrumentId") or row.get("instrumentUid") or row.get("figi") or "Заявка"),
        "mode": ORDER_MODE_NAMES.get(str(row.get("orderType")), str(row.get("orderType") or "—")),
        "status": str(row.get("executionReportStatus") or row.get("status") or "—"),
        "lots": str(row.get("lotsRequested") or row.get("quantity") or "—"),
        "executed": str(row.get("lotsExecuted") or "0"),
        "price": _price_value(row.get("initialOrderPrice") or row.get("price")) or "—",
        "direction": row.get("direction"),
        "currency": (row.get("initialOrderPrice") or {}).get("currency") if isinstance(row.get("initialOrderPrice"), dict) else None,
    }


@app.get("/v1/orders/active", response_model=wire.ActiveOrders, response_model_exclude_unset=True)
async def orders_active(c: Ctx = Depends(ctx)) -> dict:
    require_production_owner(c)
    require_account(c)
    try:
        payload = await list_active_orders(c.settings)
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc
    from bond_agent.portfolio_view import _bond, _instrument, _q
    terminal = {"EXECUTION_REPORT_STATUS_FILL", "EXECUTION_REPORT_STATUS_CANCELLED", "EXECUTION_REPORT_STATUS_REJECTED"}
    rows = [r for r in order_rows(payload) if _active_summary(r)["id"] and _active_summary(r)["status"] not in terminal]
    history = {exchange_order_id(o.result): o.instrument_name for o in _orders(c).history(limit=200)
               if o.account_id == c.settings.sandbox_account_id and o.result}
    async def summary(row: dict) -> dict:
        result = _active_summary(row)
        name = row.get("instrumentName") or row.get("name") or history.get(result["id"])
        data: dict = {}
        if row.get("instrumentUid") or row.get("figi"):
            try:
                data = await asyncio.wait_for(_instrument(c.settings, str(row.get("instrumentUid") or ""), str(row.get("figi") or "")), timeout=3) or {}
            except Exception:  # names and logos are optional; a lookup failure must not hide cancellable orders
                data = {}
        name = name or data.get("name")
        if name:
            result["instrument"] = str(name)
        # Логотип и количество в штуках — для карточки заявки «10 шт по 32 ₽», как в Т-Инвестициях.
        brand = data.get("brand") or {}
        if brand.get("logoName"):
            result["logo"] = str(brand["logoName"])
        if brand.get("logoBaseColor"):
            result["logo_color"] = str(brand["logoBaseColor"])
        try:
            lot, lots = int(float(data.get("lot") or 0)), int(float(row.get("lotsRequested") or 0))
        except (TypeError, ValueError):
            lot = lots = 0
        if lot > 0 and lots > 0:
            result["quantity"] = lot * lots
        await paper_details(result, data, str(row.get("instrumentUid") or ""), lot * lots)
        security = _q(row.get("initialSecurityPrice"))
        if result.get("accrued_rub") and security > 0 and lot * lots > 0:
            # Сумма облигационной заявки у T‑Invest уже с НКД, а клиент прибавляет accrued_rub сам:
            # цена — чистая, иначе НКД посчитан дважды (ручной тест 3 декабря 2026: 13 482 ₽ вместо 13 406 ₽).
            result["price"] = str((security * lot * lots).quantize(Decimal("0.01")))
        return result

    async def paper_details(result: dict, data: dict, uid: str, pieces: int) -> None:
        """Подпись бумаги в шторке заявки и накопленный купон облигации. Всё необязательно."""
        bond = data.get("instrumentType") == "bond"
        info: dict = {}
        if bond and uid:
            try:
                info = await asyncio.wait_for(_bond(c.settings, uid), timeout=3) or {}
            except Exception:  # noqa: BLE001
                info = {}
        code = (info.get("isin") or data.get("isin")) if bond else data.get("ticker")
        if code:
            result["code"] = str(code)
        if bond and data.get("ticker") and data.get("classCode"):
            result["instrument_id"] = f"{data['ticker']}_{data['classCode']}"
        accrued = _q(info.get("aciValue")) * pieces if bond and pieces > 0 else 0
        if accrued > 0:
            result["accrued_rub"] = float(round(accrued, 2))

    async def stop_summary(row: dict) -> dict | None:
        """Отложенная заявка в том же виде, что и биржевая: сумма, количество, цена ожидания."""
        order_id = str(row.get("stopOrderId") or "")
        if not order_id:
            return None
        uid, figi = str(row.get("instrumentUid") or ""), str(row.get("figi") or "")
        data: dict = {}
        if uid or figi:
            try:
                data = await asyncio.wait_for(_instrument(c.settings, uid, figi), timeout=3) or {}
            except Exception:  # noqa: BLE001
                data = {}
        try:
            lot, lots = int(float(data.get("lot") or 1)), int(float(row.get("lotsRequested") or 0))
        except (TypeError, ValueError):
            lot, lots = 1, 0
        limit, stop = _q(row.get("price")), _q(row.get("stopPrice"))
        unit = limit if limit > 0 else stop    # у стоп-маркета своей цены нет: считаем по цене ожидания
        brand = data.get("brand") or {}
        result = {
            "id": order_id, "instrument": str(data.get("name") or figi or "Заявка"),
            "mode": STOP_ORDER_NAMES.get(str(row.get("orderType")), "Отложенная"), "status": "STOP_ORDER_STATUS_ACTIVE",
            "lots": str(lots or "—"), "executed": "0",
            "price": format((unit * lot * lots).normalize(), "f") if unit > 0 and lots > 0 else "—",
            "direction": {"STOP_ORDER_DIRECTION_BUY": "ORDER_DIRECTION_BUY",
                          "STOP_ORDER_DIRECTION_SELL": "ORDER_DIRECTION_SELL"}.get(str(row.get("direction"))),
            "currency": row.get("currency"), "kind": "stop",
            "stop_price": format(stop.normalize(), "f") if stop > 0 else None,
        }
        if brand.get("logoName"):
            result["logo"] = str(brand["logoName"])
        if brand.get("logoBaseColor"):
            result["logo_color"] = str(brand["logoBaseColor"])
        if lots > 0:
            result["quantity"] = lot * lots
        await paper_details(result, data, uid, lot * lots)
        return result

    orders = list(await asyncio.gather(*(summary(r) for r in rows)))
    try:   # отложенные заявки — отдельный запрос: его сбой не должен прятать биржевые заявки
        stop_payload = await list_stop_orders(c.settings)
        stop_rows = [r for r in stop_payload.get("stopOrders") or [] if isinstance(r, dict)]
        stops = [s for s in await asyncio.gather(*(stop_summary(r) for r in stop_rows)) if s]
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("Stop orders unavailable: %s", safe_error_message(_root(exc), c.settings.t_invest_token))
        stops = []
    return {"orders": stops + orders}


STOP_ORDER_NAMES = {"STOP_ORDER_TYPE_STOP_LIMIT": "Стоп-лимит", "STOP_ORDER_TYPE_STOP_LOSS": "Стоп-маркет",
                    "STOP_ORDER_TYPE_TAKE_PROFIT": "Тейк-профит"}


@app.get("/v1/orders/{order_id}/state", response_model=wire.ProviderState, response_model_exclude_unset=True)
async def order_state(order_id: str, c: Ctx = Depends(ctx)) -> dict:
    require_production_owner(c)
    require_account(c)
    try:
        return {"state": mcp_data(await get_order_state(c.settings, order_id))}
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc


@app.get("/v1/orders/{order_id}/change-form", response_model=wire.OrderChangeForm, response_model_exclude_unset=True)
async def order_change_form(order_id: str, c: Ctx = Depends(ctx)) -> dict:
    """Read-only: what the client needs to edit an active order. Sends nothing to the exchange."""
    from bond_agent.invest_read import read as invest_read
    from bond_agent.order_form import change_form, market_context
    from bond_agent.portfolio_view import _bond, _instrument, _q
    require_production_owner(c)
    require_account(c)
    try:
        payload = await list_active_orders(c.settings)
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc
    row = next((r for r in order_rows(payload) if _active_summary(r)["id"] == order_id), None)
    if row is None:
        raise HTTPException(404, "Заявка уже исполнена или отменена")
    uid, figi = str(row.get("instrumentUid") or ""), str(row.get("figi") or "")
    try:
        info = dict(await _instrument(c.settings, uid, figi) or {}) if uid or figi else {}
        if info.get("instrumentType") == "bond" and uid:
            info = {**info, **(await _bond(c.settings, uid) or {}), "instrumentType": "bond"}
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc
    try:
        total = Decimal(_price_value(row.get("initialOrderPrice") or row.get("price")) or "0")
        security = _q(row.get("initialSecurityPrice"))
        pieces = Decimal(str(row.get("lotsRequested") or 0)) * Decimal(str(info.get("lot") or 0))
        if security > 0 and pieces > 0:
            # Сумма облигационной заявки у T‑Invest уже с НКД: цена из неё выходит выше лимита
            # (ручной тест 3 декабря 2026: лимит 49% → в редакторе 490,39 ₽, после правки 49,039%).
            total = security * pieces
        form = change_form(row, info, total)
    except (ValueError, InvalidOperation) as exc:
        raise HTTPException(422, str(exc) or "T-Invest не вернул цену заявки") from exc
    # Рыночная цена и доступный объём — подсказки экрана: без них заявку всё равно можно изменить.
    instrument_id = uid or figi
    book, limits = await asyncio.gather(
        invest_read(c.settings, "MarketDataService", "GetOrderBook", {"instrumentId": instrument_id, "depth": 1}),
        invest_read(c.settings, "OrdersService", "GetMaxLots", {"accountId": c.settings.sandbox_account_id, "instrumentId": instrument_id}),
        return_exceptions=True,
    ) if instrument_id else (None, None)
    return {**form, **market_context(book if isinstance(book, dict) else None, limits if isinstance(limits, dict) else None,
                                     form["direction"] == "ORDER_DIRECTION_SELL")}


class ReplaceOrder(BaseModel):
    quantity: int = Field(ge=1, le=1_000_000)
    price: str
    price_type: Literal["PRICE_TYPE_POINT", "PRICE_TYPE_CURRENCY"] = "PRICE_TYPE_POINT"
    confirm: bool = False


@app.post("/v1/orders/{order_id}/replace", response_model=wire.ProviderState, response_model_exclude_unset=True)
async def order_replace(order_id: str, body: ReplaceOrder, c: Ctx = Depends(ctx)) -> dict:
    require_production_owner(c)
    require_account(c)
    if not body.confirm:
        raise HTTPException(400, "Подтвердите изменение заявки")
    try:
        price = Decimal(body.price.strip().replace(",", "."))
    except InvalidOperation as exc:
        raise HTTPException(422, "Укажите корректную положительную цену.") from exc
    if price <= 0:
        raise HTTPException(422, "Укажите корректную положительную цену.")
    try:
        result = await replace_confirmed_order(c.settings, order_id, body.quantity, str(price), body.price_type)
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc
    return {"state": mcp_data(result)}


class ConfirmFlag(BaseModel):
    confirm: bool = False


@app.post("/v1/orders/{order_id}/cancel", response_model=wire.ProviderState, response_model_exclude_unset=True)
async def order_cancel_active(order_id: str, body: ConfirmFlag, c: Ctx = Depends(ctx)) -> dict:
    require_production_owner(c)
    require_account(c)
    if not body.confirm:
        raise HTTPException(400, "Подтвердите отмену заявки")
    try:
        result = await cancel_confirmed_order(c.settings, order_id)
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc
    try:
        # Карточка этой заявки в чате больше не должна выглядеть активной.
        _orders(c).mark_withdrawn(order_id)
    except Exception:  # noqa: BLE001 — отмена на бирже уже прошла; отметка в журнале вторична
        logging.getLogger(__name__).warning("Could not mark the chat order as withdrawn")
    return {"state": mcp_data(result)}


@app.post("/v1/stop-orders/{order_id}/cancel", response_model=wire.ProviderState, response_model_exclude_unset=True)
async def stop_order_cancel(order_id: str, body: ConfirmFlag, c: Ctx = Depends(ctx)) -> dict:
    require_production_owner(c)
    require_account(c)
    if not body.confirm:
        raise HTTPException(400, "Подтвердите отмену заявки")
    try:
        result = await cancel_confirmed_stop_order(c.settings, order_id)
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc
    return {"state": mcp_data(result)}


@app.get("/v1/orders/history", response_model=wire.OrderHistory, response_model_exclude_unset=True)
async def orders_history(c: Ctx = Depends(ctx)) -> dict:
    # Сделки — что реально исполнилось на счёте (включая покупки корзиной); заявки — журнал подтверждений.
    deals: list[dict] = []
    if c.settings.sandbox_account_id:
        try:
            if not c.settings.is_sandbox:
                require_production_owner(c)
            # Один и тот же разбор операций на тестовом и на реальном счёте: названия, логотипы, значки.
            deals = await account_deals(c.settings, c.settings.sandbox_account_id)
        except Exception as exc:  # noqa: BLE001 — без сделок экран всё равно покажет журнал заявок
            logging.getLogger(__name__).warning("Deals unavailable: %s", safe_error_message(_root(exc), c.settings.t_invest_token))
    items = []
    history = _orders(c).history(limit=50)
    brands = await brands_for(c.settings, [o.instrument_id for o in history])
    for o, brand in zip(history, brands):
        items.append({
            "logo": (brand or {}).get("logo"),
            "logo_color": (brand or {}).get("color") or None,
            "request_id": o.request_id,
            "time": o.updated_at.isoformat(),
            "instrument_name": o.instrument_name,
            "instrument_id": o.instrument_id,
            "mode": ORDER_MODE_NAMES.get(o.order_type, o.order_type),
            "direction": o.direction,
            "quantity": o.quantity,
            "price": str(o.price) if o.price is not None else None,
            "status": o.status,
            "exchange_id": exchange_order_id(o.result),
            "result": mcp_data(o.result) if isinstance(o.result, dict) else o.result,
        })
    return {"orders": items, "deals": deals}


# ---------- база знаний и документы ----------

def _rag(c: Ctx) -> RAGIndex:
    return RAGIndex.from_settings(c.settings)


@app.get("/v1/knowledge", response_model=wire.Knowledge, response_model_exclude_unset=True)
def knowledge(c: Ctx = Depends(ctx)) -> dict:
    try:
        index = _rag(c)
        return {"stats": index.stats(), "documents": index.list_documents(limit=10)}
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc


class KnowledgeQuery(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    mode: Literal["hybrid", "semantic", "fulltext"] = "hybrid"


@app.post("/v1/knowledge/search", response_model=wire.SearchResults, response_model_exclude_unset=True)
def knowledge_search(body: KnowledgeQuery, c: Ctx = Depends(ctx)) -> dict:
    try:
        results = _rag(c).search(body.query, limit=5, mode=body.mode)
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc
    return {"results": [{"title": str(r.get("title") or "Без названия"), "score": float(r.get("score") or 0),
                         "excerpt": str(r.get("excerpt", ""))[:600], "url": str(r.get("url", ""))} for r in results]}


@app.get("/v1/knowledge/chunks", response_model=wire.Chunks, response_model_exclude_unset=True)
def knowledge_chunks(c: Ctx = Depends(ctx)) -> dict:
    try:
        chunks = _rag(c).list_chunks(limit=10)
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc
    return {"chunks": [{"id": str(ch.get("id", i)), "title": str(ch.get("title") or "Без названия"),
                        "agency": str(ch.get("agency") or ""), "excerpt": str(ch.get("excerpt", ""))[:600],
                        "url": str(ch.get("url", ""))} for i, ch in enumerate(chunks)]}


ALLOWED_DOCUMENTS = (".pdf", ".txt", ".md", ".csv", ".tsv", ".xlsx")


class DocumentUpload(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    mime_type: str | None = None
    content_base64: str


@app.post("/v1/knowledge/documents", response_model=wire.Ingest, response_model_exclude_unset=True)
def knowledge_upload(body: DocumentUpload, c: Ctx = Depends(ctx)) -> dict:
    return _ingest(c, body.filename, _decode_document(body), body.mime_type)


def _decode_document(body: DocumentUpload, *, extra_formats: tuple[str, ...] = ()) -> bytes:
    if not body.filename.lower().endswith(ALLOWED_DOCUMENTS + extra_formats):
        formats = "PDF, XLSX, TXT, Markdown, CSV и TSV"
        if extra_formats:
            formats += ", а также JPG, PNG и WebP"
        raise HTTPException(422, "Поддерживаются " + formats)
    try:
        data = base64.b64decode(body.content_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(422, "Файл повреждён") from exc
    if len(data) > MAX_DOCUMENT_BYTES:
        raise HTTPException(413, "Файл больше 20 МБ")
    return data


class ChatAttachmentUpload(DocumentUpload):
    id: UUID


@app.post("/v1/chat/attachments", response_model=wire.SavedMessage, response_model_exclude_unset=True)
async def upload_chat_attachment(body: ChatAttachmentUpload, c: Ctx = Depends(ctx)) -> dict:
    from bond_agent.chat_documents import CHAT_PHOTO_EXTENSIONS, ChatDocuments

    data = _decode_document(body, extra_formats=CHAT_PHOTO_EXTENSIONS)
    state = c.store.read_state(c.user.user_id, "chat")["state"] or {}
    message_id = str(body.id)
    previous = next((msg for msg in state.get("messages", [])
                     if msg["id"] == message_id and msg.get("attachment")), None)
    if previous:
        return previous
    try:
        attachment = await asyncio.to_thread(
            ChatDocuments(c.settings, []).ingest, body.filename, data, body.mime_type,
            f"{c.user.user_id}/{message_id}",
        )
    except ValueError as exc:
        raise HTTPException(422, safe_error_message(exc)) from exc
    except Exception as exc:
        raise c.error(exc) from exc
    message = {"id": message_id, "me": True, "text": attachment["filename"],
               "created_at": time.time(), "attachment": attachment}
    async with _chat_lock(c.user.user_id):
        saved = c.store.append_chat_attachment(c.user.user_id, message, epoch=state.get("attachment_epoch"))
    if saved is None:
        raise HTTPException(409, "История чата очищена. Прикрепите файл ещё раз.")
    return saved


@app.get("/v1/chat/attachments/{id}", response_model=wire.ChatAttachmentContent)
def download_chat_attachment(id: UUID, c: Ctx = Depends(ctx)) -> dict:
    from bond_agent.chat_documents import ChatDocuments

    state = c.store.read_state(c.user.user_id, "chat")["state"] or {}
    attachment = next((msg["attachment"] for msg in state.get("messages", [])
                       if msg["id"] == str(id) and msg.get("attachment")), None)
    if attachment is None:
        raise HTTPException(404, "Вложение не найдено")
    try:
        data = ChatDocuments(c.settings, []).original(attachment)
    except FileNotFoundError as exc:
        raise HTTPException(404, "Файл недоступен") from exc
    return {"filename": attachment["filename"], "mime_type": attachment["mime_type"],
            "content_base64": base64.b64encode(data).decode("ascii")}


class PastedText(BaseModel):
    text: str = Field(min_length=1, max_length=200_000)


@app.post("/v1/knowledge/text", response_model=wire.Ingest, response_model_exclude_unset=True)
def knowledge_text(body: PastedText, c: Ctx = Depends(ctx)) -> dict:
    return _ingest(c, "вставленный-текст.txt", body.text.encode("utf-8"), "text/plain")


def _ingest(c: Ctx, filename: str, data: bytes, mime: str | None) -> dict:
    try:
        meta = DocumentStore(c.settings.documents_dir, _rag(c)).ingest(filename, data, mime)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, "Не удалось обработать документ: " + safe_error_message(_root(exc))) from exc
    return {"document_id": meta["document_id"], "chunks": meta["chunks"], "pages": meta.get("pages"),
            "rows": meta.get("rows"), "columns": len(meta["columns"]) if meta.get("columns") else None}


# ---------- диагностика ----------

@app.get("/v1/diagnostics/mcp", response_model=wire.Diagnostics, response_model_exclude_unset=True)
async def diagnostics_mcp(c: Ctx = Depends(ctx)) -> dict:
    try:
        inventory = await inspect_mcp_tools(c.settings)
    except Exception as exc:  # noqa: BLE001
        raise c.error(exc) from exc
    return {"allowed": sum(1 for i in inventory if i["allowed"]), "blocked": sum(1 for i in inventory if not i["allowed"]),
            "tools": inventory}


# One canonical schema is served by /openapi.json and checked by CI.
def _openapi():
    if app.openapi_schema is None:
        from bond_agent.api_contract import openapi_document
        app.openapi_schema = openapi_document(app)
    return app.openapi_schema


app.openapi = _openapi
