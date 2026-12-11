from __future__ import annotations

import json
import asyncio
import logging
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from anyio import BrokenResourceError, ClosedResourceError, EndOfStream
from mcp import ClientSession, McpError

from .security import ToolDecision, classify_mcp_tool, to_openai_tool
from .config import PRODUCTION_MCP_URL, SANDBOX_MCP_URL
from .mcp_transport import MCPConnection, lease_mcp_connection, list_session_tools
from .errors import TInvestReadError
from .invest_transport import is_transient_read_failure, retry_invest_read
from .source_cache import SourceCache, source_key


MAX_TOOL_RESULT_CHARS = 50_000
MAX_BOND_CATALOG_ROWS = 12
CATALOG_FRESH_SECONDS = 300
CATALOG_MAX_AGE_SECONDS = 900
MAX_CATALOG_REFRESHES = 6
_MCP_READ_TIMEOUTS = (18, 30)
_MCP_CONNECT_TIMEOUTS = (12, 16)
_catalog_refreshes: dict[tuple[asyncio.AbstractEventLoop, Path, str], asyncio.Task[None]] = {}
ACCOUNT_SCOPED_TOOL_NAMES = frozenset(
    {
        "invest_get_blocked_guarantee",
        "invest_get_operations",
        "invest_get_portfolio",
        "invest_get_positions",
        "invest_get_max_lots",
        "invest_get_order_price",
        "invest_get_order_state",
        "invest_get_orders",
        "invest_get_stoporders",
        "invest_get_broker_account_margin",
    }
)
CONFIRMED_TRADE_TOOL_NAMES = frozenset(
    # Отложенные заявки можно только отменять: создавать их приложение не умеет.
    {"invest_create_order", "invest_cancel_order", "invest_replace_order", "invest_cancel_stoporder"}
)
BOND_CATALOG_FIELDS = (
    "ticker",
    "classCode",
    "isin",
    "name",
    "lot",
    "currency",
    "maturityDate",
    "callDate",
    "nominal",
    "aciValue",
    "couponQuantityPerYear",
    "floatingCouponFlag",
    "perpetualFlag",
    "amortizationFlag",
    "apiTradeAvailableFlag",
    "forQualInvestorFlag",
    "first1minCandleDate",
)


def _is_public_sector_bond(item: dict[str, Any]) -> bool:
    name = str(item.get("name", "")).lower()
    return any(
        marker in name
        for marker in (
            "офз",
            "область",
            "республика",
            "край ",
            "г. москва",
            "санкт-петербург",
            "министерство финансов",
        )
    )


def _compact_bond_catalog(data: dict[str, Any], arguments: dict[str, Any]) -> dict[str, Any]:
    instruments = data.get("instruments")
    if not isinstance(instruments, list):
        return data

    requested_currency = str(arguments.get("currency", "")).lower()
    eligible: list[dict[str, Any]] = []
    for raw in instruments:
        if not isinstance(raw, dict) or not raw.get("apiTradeAvailableFlag", True):
            continue
        if raw.get("perpetualFlag"):
            continue
        nominal = raw.get("nominal") or {}
        nominal_currency = str(nominal.get("currency", "")).lower()
        if requested_currency and nominal_currency and nominal_currency != requested_currency:
            continue
        eligible.append({key: raw[key] for key in BOND_CATALOG_FIELDS if key in raw})

    non_qualified = [row for row in eligible if not row.get("forQualInvestorFlag")]
    qualified = [row for row in eligible if row.get("forQualInvestorFlag")]
    non_qualified.sort(key=lambda row: str(row.get("maturityDate", "")), reverse=True)
    qualified.sort(key=lambda row: str(row.get("maturityDate", "")), reverse=True)
    ordered = non_qualified + qualified
    public = [row for row in ordered if _is_public_sector_bond(row)][:4]
    corporate = [row for row in ordered if not _is_public_sector_bond(row)][:8]

    selected: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for row in public + corporate:
        identity = (str(row.get("ticker", "")), str(row.get("classCode", "")))
        if identity in seen:
            continue
        seen.add(identity)
        selected.append(row)
        if len(selected) >= MAX_BOND_CATALOG_ROWS:
            break
    return {
        "instruments": selected,
        "total_returned_by_mcp": len(instruments),
        "eligible_after_local_safety_filters": len(eligible),
        "catalog_compacted": len(selected) < len(instruments),
        "selection_note": (
            "Каталог сокращён локально: торгуемые непогашенные рублёвые выпуски; "
            "сохранены государственные/региональные и корпоративные кандидаты. "
            "Перед выводом проверь цену, доходность, оферту, амортизацию и рейтинг."
        ),
    }


def compact_mcp_payload(
    name: str, payload: dict[str, Any], arguments: dict[str, Any]
) -> dict[str, Any]:
    """Bound large public reads before serializing them for chat."""

    if name not in {"invest_list_bonds", "invest_get_last_trades"} or payload.get("isError"):
        return payload
    content = payload.get("content")
    if not isinstance(content, list):
        return payload
    compacted_content: list[Any] = []
    for item in content:
        if not isinstance(item, dict) or item.get("type") != "text":
            compacted_content.append(item)
            continue
        raw_text = item.get("text")
        if not isinstance(raw_text, str):
            compacted_content.append(item)
            continue
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError:
            compacted_content.append(item)
            continue
        if isinstance(data, dict):
            if name == "invest_list_bonds":
                data = _compact_bond_catalog(data, arguments)
            elif isinstance(data.get("trades"), list) and len(data["trades"]) > 50:
                trades = [r for r in data["trades"] if isinstance(r, dict)]
                data = {**data, "trades": sorted(trades, key=lambda row: str(row.get("time", "")))[-50:],
                        "tradesTruncated": True, "totalTrades": len(trades)}
            item = {**item, "text": json.dumps(data, ensure_ascii=False)}
        compacted_content.append(item)
    # structuredContent duplicates the original response. Text content is the canonical chat input.
    return {
        key: value
        for key, value in {**payload, "content": compacted_content}.items()
        if key != "structuredContent"
    }


def restrict_account_payload(
    name: str,
    payload: dict[str, Any],
    account_id: str,
) -> dict[str, Any]:
    """Hide other users' sandbox accounts from a user-scoped agent session."""

    if name != "invest_list_accounts":
        return payload
    content = payload.get("content")
    if not isinstance(content, list):
        return payload
    restricted_content: list[Any] = []
    for item in content:
        if not isinstance(item, dict) or item.get("type") != "text":
            restricted_content.append(item)
            continue
        try:
            data = json.loads(str(item.get("text", "")))
        except json.JSONDecodeError:
            restricted_content.append(item)
            continue
        if isinstance(data, dict) and isinstance(data.get("accounts"), list):
            data["accounts"] = [
                account
                for account in data["accounts"]
                if isinstance(account, dict) and str(account.get("id")) == account_id
            ]
            item = {**item, "text": json.dumps(data, ensure_ascii=False)}
        restricted_content.append(item)
    return {
        key: value
        for key, value in {**payload, "content": restricted_content}.items()
        if key != "structuredContent"
    }


def normalize_mcp_arguments(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Apply safe canonical values where provider schemas are case-sensitive."""

    normalized = dict(arguments)
    if name == "invest_list_bonds":
        normalized["currency"] = str(normalized.get("currency") or "rub").lower()
        normalized["instrumentStatus"] = "INSTRUMENT_STATUS_BASE"
        normalized["maturityDateFrom"] = str(
            normalized.get("maturityDateFrom") or date.today().isoformat()
        )
        normalized["perpetualFlag"] = False
        normalized["responseView"] = ["FULL"]
    return normalized


def _catalog_data(payload: dict[str, Any]) -> dict[str, Any]:
    data = payload.get("structuredContent")
    if isinstance(data, dict):
        return data
    for item in payload.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            try:
                data = json.loads(str(item.get("text", "")))
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict):
                return data
    return {}


async def close_catalog_refreshes() -> None:
    loop = asyncio.get_running_loop()
    tasks = [task for key, task in _catalog_refreshes.items() if key[0] is loop]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


def _is_expired_mcp_session(exc: Exception) -> bool:
    if isinstance(exc, McpError):
        return abs(exc.error.code) == 32600 and exc.error.message.casefold() == "session terminated"
    return isinstance(exc, (BrokenResourceError, ClosedResourceError, EndOfStream))


def _is_transient_mcp_read(exc: Exception) -> bool:
    if isinstance(exc, ExceptionGroup):
        return all(_is_transient_mcp_read(error) for error in exc.exceptions)
    return _is_expired_mcp_session(exc) or is_transient_read_failure(exc)


@dataclass
class ToolInventoryItem:
    name: str
    description: str
    decision: ToolDecision


class TInvestMCPGateway:
    """Account-scoped guard over a leased T-Invest MCP session."""

    def __init__(self, url: str, token: str, account_id: str = "", *, production_confirmed: bool = False,
                 allow_account_discovery: bool = False) -> None:
        self.url = url
        self.token = token
        self.account_id = account_id
        self.production_confirmed = production_confirmed
        self.allow_account_discovery = allow_account_discovery
        self._stack = AsyncExitStack()
        self.session: ClientSession | None = None
        self._connection: MCPConnection | None = None
        self._reconnect = asyncio.Lock()
        self._allowed_names: set[str] = set()
        self._raw_tools: list[Any] = []
        self._instrument_ids: dict[str, str | None] = {}
        self._source_cache = SourceCache()
        self._requests = asyncio.Semaphore(3)
        self.observation_sink = None

    def _remember_instrument_ids(self, payload: dict[str, Any]) -> None:
        data = _catalog_data(payload)
        for field in ("instruments", "positions"):
            rows = data.get(field)
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                ticker, class_code = row.get("ticker"), row.get("classCode")
                if not ticker or not class_code:
                    continue
                canonical = f"{ticker}_{class_code}"
                for key in ("ticker", "isin", "figi", "instrumentUid", "uid"):
                    alias = row.get(key)
                    if isinstance(alias, str) and alias:
                        # Never guess a class if the same alias appeared twice.
                        previous = self._instrument_ids.get(alias, canonical)
                        self._instrument_ids[alias] = canonical if previous == canonical else None

    async def __aenter__(self) -> "TInvestMCPGateway":
        try:
            async def connect(_retry: bool) -> None:
                await self._connect()

            await retry_invest_read("MCP initialize", connect, timeouts=_MCP_CONNECT_TIMEOUTS,
                                    retryable=_is_transient_mcp_read)
            return self
        except BaseException:
            await self._stack.aclose()
            raise

    async def __aexit__(self, *exc_info: object) -> None:
        await self._stack.aclose()
        self._connection = None
        self.session = None

    async def _connect(self) -> None:
        connection = await self._stack.enter_async_context(lease_mcp_connection(self.url, self.token))
        self._connection = connection
        self.session = connection.session
        self._set_tools(connection.tools)

    async def refresh_tools(self) -> None:
        if self.session is None:
            raise RuntimeError("MCP session is not connected")
        self._set_tools(await list_session_tools(self.session))

    def _set_tools(self, tools) -> None:
        self._raw_tools = list(tools)
        self._allowed_names = {
            tool.name
            for tool in self._raw_tools
            if classify_mcp_tool(tool.name, tool.description).allowed
        }

    async def _call_tool_once(self, name: str, arguments: dict):
        session, connection = self.session, self._connection
        if session is None:
            raise RuntimeError("MCP session is not connected")
        try:
            return await session.call_tool(name, arguments=arguments)
        except Exception as exc:
            if connection is not None and _is_expired_mcp_session(exc):
                connection.retire()
            raise

    async def _read_tool(self, name: str, arguments: dict):
        connection = self._connection

        async def request(retry: bool):
            nonlocal connection
            if retry:
                if connection is not None:
                    connection.retire()
                    async with self._reconnect:
                        if self._connection is connection:
                            await self._connect()
                if name not in self._allowed_names:
                    raise PermissionError(f"MCP tool '{name}' is not in the read-only allow-list")
            connection = self._connection
            return await self._call_tool_once(name, arguments)

        try:
            return await retry_invest_read(name, request, timeouts=_MCP_READ_TIMEOUTS,
                                           retryable=_is_transient_mcp_read)
        except TInvestReadError:
            if connection is not None:
                connection.retire()
            raise

    def inventory(self) -> list[ToolInventoryItem]:
        return [
            ToolInventoryItem(
                name=tool.name,
                description=tool.description or "",
                decision=classify_mcp_tool(tool.name, tool.description),
            )
            for tool in self._raw_tools
        ]

    def openai_tools(self, names: set[str] | frozenset[str] | None = None) -> list[dict]:
        selected = self._allowed_names if names is None else self._allowed_names.intersection(names)
        return [to_openai_tool(tool) for tool in self._raw_tools if tool.name in selected]

    async def call(self, name: str, arguments: dict) -> str:
        if self.session is None:
            raise RuntimeError("MCP session is not connected")
        if name not in self._allowed_names:
            raise PermissionError(f"MCP tool '{name}' is not in the read-only allow-list")
        if name in ACCOUNT_SCOPED_TOOL_NAMES and not self.account_id:
            raise PermissionError("Сначала выберите счёт")
        if self.account_id and name in ACCOUNT_SCOPED_TOOL_NAMES:
            requested_account = arguments.get("accountId") or arguments.get("account_id")
            if requested_account and str(requested_account) != self.account_id:
                raise PermissionError("Запрошен счёт, не выбранный в профиле")
            arguments = {**arguments, "accountId": self.account_id}
        arguments = normalize_mcp_arguments(name, arguments)
        if name == "invest_get_market_values":
            identifiers = arguments.get("instrumentId")
            if isinstance(identifiers, list):
                arguments["instrumentId"] = [
                    self._instrument_ids.get(str(identifier)) or str(identifier)
                    for identifier in identifiers
                ]
            arguments["values"] = [
                "INSTRUMENT_VALUE_LAST_PRICE",
                "INSTRUMENT_VALUE_YIELD",
            ]
        elif name in {"invest_get_orderbook", "invest_get_last_trades"}:
            identifier = arguments.get("instrumentId")
            if isinstance(identifier, str):
                arguments["instrumentId"] = self._instrument_ids.get(identifier) or identifier
        payload = await self._read_source(name, arguments)
        payload = compact_mcp_payload(name, payload, arguments)
        if not (name == "invest_list_accounts" and self.allow_account_discovery):
            payload = restrict_account_payload(name, payload, self.account_id)
        self._remember_instrument_ids(payload)
        serialized = json.dumps(payload, ensure_ascii=False, default=str)
        if self.observation_sink is not None and len(serialized) <= MAX_TOOL_RESULT_CHARS:
            await asyncio.to_thread(self.observation_sink, name, arguments, serialized)
        if len(serialized) > MAX_TOOL_RESULT_CHARS:
            return json.dumps(
                {
                    "truncated": True,
                    "original_characters": len(serialized),
                    "content_prefix": serialized[:MAX_TOOL_RESULT_CHARS],
                },
                ensure_ascii=False,
            )
        return serialized

    async def _fetch_source(self, name: str, arguments: dict) -> dict:
        async with self._requests:
            result = await self._read_tool(name, arguments)
        return result.model_dump(mode="json", exclude_none=True) if hasattr(result, "model_dump") else {"content": str(result)}

    async def news_page(self, arguments: dict) -> dict:
        name = "invest_get_news"
        if self.session is None or name not in self._allowed_names:
            raise PermissionError("T-Invest MCP news tool is unavailable")
        payload = await self._fetch_source(name, arguments)
        page = _catalog_data(payload)
        if payload.get("isError") or page.get("error") or not isinstance(page.get("items"), list):
            raise TInvestReadError("T-Invest MCP news did not return a list of items")
        return page

    async def _read_catalog(self, arguments: dict, *, allow_recent: bool) -> dict:
        name = "invest_list_bonds"
        key = source_key("mcp-catalog-v2", self.url, self.token, arguments)

        async def load(gateway: TInvestMCPGateway) -> dict:
            payload = await gateway._fetch_source(name, arguments)
            return {"payload": payload, "fetched_at": time.time()}

        def valid(snapshot: dict) -> bool:
            payload = snapshot["payload"]
            data = _catalog_data(payload)
            instruments = data.get("instruments")
            return (not (payload.get("isError") or payload.get("error") or data.get("error"))
                    and isinstance(instruments, list) and bool(instruments))

        async def load_snapshot(loader, max_age):
            return await self._source_cache.get_or_load(
                key, loader, ttl=CATALOG_MAX_AGE_SECONDS, max_age=max_age, cacheable=valid,
            )

        snapshot = await load_snapshot(lambda: load(self), None if allow_recent else CATALOG_FRESH_SECONDS)
        if allow_recent and time.time() - snapshot["fetched_at"] >= CATALOG_FRESH_SECONDS:
            task_key = (asyncio.get_running_loop(), self._source_cache.path.absolute(), key)
            if task_key not in _catalog_refreshes and len(_catalog_refreshes) < MAX_CATALOG_REFRESHES:
                async def refresh():
                    try:
                        async def reload():
                            # The request may finish before the refresh. Lease a separate gateway.
                            async with TInvestMCPGateway(self.url, self.token) as gateway:
                                if name not in gateway._allowed_names:
                                    raise PermissionError("invest_list_bonds is not in the read-only allow-list")
                                fresh = await load(gateway)
                            if not valid(fresh):
                                raise RuntimeError("T-Invest catalog refresh returned no data")
                            return fresh
                        await load_snapshot(reload, CATALOG_FRESH_SECONDS)
                    except Exception as exc:
                        logging.getLogger(__name__).warning("Bond catalog refresh deferred: %s", type(exc).__name__)
                        await asyncio.sleep(20)

                task = asyncio.create_task(refresh())
                _catalog_refreshes[task_key] = task
                task.add_done_callback(lambda _: _catalog_refreshes.pop(task_key, None))
        return snapshot["payload"]

    async def _read_source(self, name: str, arguments: dict) -> dict:
        if name == "invest_list_bonds":
            return await self._read_catalog(arguments, allow_recent=False)
        # Positive allow-list: account reads, accrued interest, quotes, order books,
        # execution checks and mutations always reach the upstream source.
        if name != "invest_find_instrument":
            return await self._fetch_source(name, arguments)
        def valid(payload):
            if payload.get("isError") or payload.get("error"):
                return False
            for item in payload.get("content") or []:
                if isinstance(item, dict) and item.get("type") == "text":
                    try:
                        data = json.loads(item.get("text", ""))
                    except (ValueError, TypeError):
                        continue
                    if isinstance(data, dict) and data.get("error"):
                        return False
            return True
        # Credential-scoped keys prevent sharing data across differing provider entitlements.
        return await self._source_cache.get_or_load(
            source_key("mcp-v1", self.url, self.token, name, arguments),
            lambda: self._fetch_source(name, arguments), ttl=1800, cacheable=valid,
        )

    async def full_bond_catalog(self, arguments: dict, *, allow_recent: bool = False) -> list[dict[str, Any]]:
        """Полный каталог облигаций для детерминированного кода (не для контекста модели)."""

        if self.session is None:
            raise RuntimeError("MCP session is not connected")
        if "invest_list_bonds" not in self._allowed_names:
            raise PermissionError("invest_list_bonds is not in the read-only allow-list")
        normalized = normalize_mcp_arguments("invest_list_bonds", arguments)
        payload = await self._read_catalog(normalized, allow_recent=allow_recent)
        if payload.get("isError"):
            raise RuntimeError("T‑Invest не вернул каталог облигаций. Попробуйте позже.")
        if self.observation_sink is not None:
            compact = json.dumps(compact_mcp_payload("invest_list_bonds", payload, arguments), ensure_ascii=False)
            await asyncio.to_thread(self.observation_sink, "invest_list_bonds", arguments, compact)
        data = _catalog_data(payload)
        instruments = [row for row in (data.get("instruments") or []) if isinstance(row, dict)]
        for row in instruments:
            ticker, class_code = str(row.get("ticker", "")), str(row.get("classCode", ""))
            if ticker and class_code:
                self._instrument_ids[ticker] = f"{ticker}_{class_code}"
        return instruments

    async def call_confirmed_trade(self, name: str, arguments: dict) -> str:
        """Execute an explicitly UI-confirmed sandbox mutation.

        These methods remain absent from the model tool list and can only be
        reached from the controller after a separate human confirmation.
        """

        if self.session is None:
            raise RuntimeError("MCP session is not connected")
        endpoint = self.url.rstrip("/")
        if endpoint == PRODUCTION_MCP_URL.rstrip("/") and not self.production_confirmed:
            raise PermissionError("Боевой вызов не прошёл серверное подтверждение")
        if endpoint not in {SANDBOX_MCP_URL.rstrip("/"), PRODUCTION_MCP_URL.rstrip("/")}:
            raise PermissionError("Неизвестный торговый контур T‑Invest")
        if not self.account_id:
            raise PermissionError("Сначала выберите счёт")
        if name not in CONFIRMED_TRADE_TOOL_NAMES:
            raise PermissionError("Эта торговая операция не поддерживает ручное подтверждение")
        if not any(tool.name == name for tool in self._raw_tools):
            raise RuntimeError(f"T-Invest MCP не предоставляет {name}")
        if self.account_id:
            requested_account = arguments.get("accountId") or arguments.get("account_id")
            if requested_account and str(requested_account) != self.account_id:
                raise PermissionError("Запрошен счёт, не выбранный в профиле")
            arguments = {**arguments, "accountId": self.account_id}
        result = await self._call_tool_once(name, arguments)
        if hasattr(result, "model_dump"):
            payload = result.model_dump(mode="json", exclude_none=True)
        else:
            payload = {"content": str(result)}
        serialized = json.dumps(payload, ensure_ascii=False, default=str)
        if len(serialized) > MAX_TOOL_RESULT_CHARS:
            raise RuntimeError("Trade result is unexpectedly large")
        return serialized
