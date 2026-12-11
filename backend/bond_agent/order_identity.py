"""Verify instrument identity before presenting a model-generated trade proposal."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

import httpx

from .config import Settings
from .invest_read import read
from .monitor import read_account
from .orders import SandboxBuyOrder
from .portfolio_view import _q


class OrderIdentityError(ValueError):
    pass


def _name(value: str) -> str:
    # The same Russian bond name is published with both Latin P and Cyrillic Р.
    value = value.casefold().translate(str.maketrans("aceopxy", "асеорху"))
    return re.sub(r"[^\w]", "", value)


@dataclass(frozen=True)
class VerifiedOrder:
    order: SandboxBuyOrder
    provider_id: str
    nominal: Decimal | None


async def verify_order(settings: Settings, order: SandboxBuyOrder, *, allow_name_lookup: bool = False) -> VerifiedOrder:
    if not settings.sandbox_account_id or order.account_id != settings.sandbox_account_id:
        raise PermissionError("Заявка относится к другому счёту. Выберите счёт и подготовьте её заново.")
    if order.direction == "ORDER_DIRECTION_SELL":
        account = await read_account(settings, order.account_id)
        matches = [h for h in account.holdings if order.instrument_id in {h.instrument_id, h.uid}]
        catalog_resolved = False
        if not matches and "_" not in order.instrument_id:
            try:
                UUID(order.instrument_id)
                id_type = "INSTRUMENT_ID_TYPE_UID"
            except ValueError:
                id_type = "INSTRUMENT_ID_TYPE_FIGI"
            try:
                data = await read(settings, "InstrumentsService", "BondBy", {"idType": id_type, "id": order.instrument_id})
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != 404:
                    raise
                data = {}
            card = data.get("instrument") or {}
            uid = card.get("uid")
            ticker, board = card.get("ticker"), card.get("classCode")
            canonical = f"{ticker}_{board}" if ticker and board else None
            catalog_resolved = bool(uid or canonical)
            matches = [h for h in account.holdings
                       if (uid and h.uid == uid) or (canonical and h.instrument_id == canonical)]
        if not matches and allow_name_lookup and not catalog_resolved:
            matches = [h for h in account.holdings if h.name and _name(h.name) == _name(order.instrument_name)]
        if len(matches) != 1 or not matches[0].instrument_id or not matches[0].name:
            raise OrderIdentityError("Не удалось подтвердить выпуск из заявки в текущем портфеле. Пересоздайте заявку по данным счёта.")
        holding = matches[0]
        if order.instrument_name != "Облигация" and _name(holding.name) != _name(order.instrument_name):
            raise OrderIdentityError("Название и реквизиты выпуска не совпадают. Пересоздайте заявку по данным счёта.")
        if order.quantity > holding.lots:
            raise ValueError(f"Доступно к продаже {holding.lots} лот. Заявка на {order.quantity} лот. не подготовлена.")
        return VerifiedOrder(order.model_copy(update={"instrument_id": holding.instrument_id, "instrument_name": holding.name}),
                             holding.uid or holding.instrument_id, holding.nominal)
    identifier = order.instrument_id
    ticker, sep, board = identifier.rpartition("_")
    if sep and ticker and board:
        args = {"idType": "INSTRUMENT_ID_TYPE_TICKER", "id": ticker, "classCode": board}
    else:
        try:
            UUID(identifier)
            id_type = "INSTRUMENT_ID_TYPE_UID"
        except ValueError:
            id_type = "INSTRUMENT_ID_TYPE_FIGI"
        args = {"idType": id_type, "id": identifier}
    data = await read(settings, "InstrumentsService", "BondBy", args)
    card = data.get("instrument") or {}
    if not card.get("ticker") or not card.get("classCode") or not card.get("name"):
        raise OrderIdentityError("Не удалось подтвердить реквизиты выпуска. Пересоздайте заявку по данным каталога.")
    if sep and (card["ticker"] != ticker or card["classCode"] != board):
        raise OrderIdentityError("Реквизиты выпуска изменились. Пересоздайте заявку по данным каталога.")
    if order.instrument_name != "Облигация" and _name(order.instrument_name) != _name(card["name"]):
        raise OrderIdentityError("Название и реквизиты выпуска не совпадают. Пересоздайте заявку по данным каталога.")
    canonical = f"{card['ticker']}_{card['classCode']}"
    nominal = _q(card.get("nominal"))
    return VerifiedOrder(order.model_copy(update={"instrument_id": canonical, "instrument_name": card["name"]}),
                         str(card.get("uid") or card.get("figi") or canonical), nominal if nominal > 0 else None)
