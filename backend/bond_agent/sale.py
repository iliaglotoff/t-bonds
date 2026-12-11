"""Prepare straightforward sales from verified holdings, without model-priced orders."""
from __future__ import annotations

import asyncio
import re

from .config import Settings
from .orders import OrderProposalStore
from .portfolio_view import _account_read, _bond, _q, issuer_name
from .purchase import NUMBER_WORDS, name_query
from .mcp_gateway import TInvestMCPGateway
from .purchase import _decode
from .order_identity import _name


async def prepare_simple_sale(settings: Settings, store: OrderProposalStore, text: str) -> str | None:
    """One named holding, an explicit quantity/all, and no conditional/multileg instruction.

    Sandbox defaults to market; production retains its limit-only restriction.
    Explicit limit prices and complex instructions remain in the general agent flow.
    """
    match = re.match(r"^\s*продай(?:те)?\s+(.+?)\s*[.!]?\s*$", text, re.I)
    if not match or not settings.sandbox_account_id:
        return None
    rest = match.group(1)
    # A request to rebuild a broken proposal uses a fresh bid, never the model's
    # previous invented identifier or stale rouble price.
    current_limit = bool(re.search(r"лимитн\w*\s+заявк\w*\s+по\s+текущ\w*\s+цен\w*(?:\s+спроса)?", rest, re.I))
    if re.search(r"если|когда|затем|после|перед|стоп|\bна\s+\d|\sи\s", rest, re.I) or (re.search(r"лимит", rest, re.I) and not current_limit):
        return None
    if current_limit:
        rest = re.sub(r"лимитн\w*\s+заявк\w*\s+по\s+текущ\w*\s+цен\w*(?:\s+спроса)?", " ", rest, flags=re.I)
    if re.search(r"(?:-\s*\d+|\d+[.,]\d+)\s*(?:штук|шт|бумаг|облигаци|лот)", rest, re.I):
        return "Укажите целое положительное количество облигаций или лотов. Заявка не подготовлена."
    counted = re.search(r"(?<!\w)(\d+|" + "|".join(NUMBER_WORDS) + r")\s*(штук\w*|шт\.?|бумаг\w*|облигаци\w*|лот\w*)", rest, re.I)
    all_pieces = bool(re.search(r"\b(?:все|всё|всю)\b", rest, re.I))
    single_ofz_from_portfolio = bool(re.fullmatch(
        r"офз(?:\s+\d{5})?(?:\s+(?:в|из)\s+(?:мо[её]м\s+|моего\s+)?портфел[ея])?",
        rest.strip(), re.I,
    ))
    all_pieces |= single_ofz_from_portfolio
    if not counted and not all_pieces:
        return None
    query_text = rest[:counted.start()] + " " + rest[counted.end():] if counted else rest
    query_text = re.sub(r"\b(?:всю|все|всё|позицию|позиции|в|из|моего|моём|моем|портфеля|портфеле)\b", " ", query_text, flags=re.I)
    query = _name(name_query(query_text))
    numbers = set(re.findall(r"\d+", name_query(query_text)))
    try:
        portfolio = await _account_read(settings, "GetSandboxPortfolio", {"accountId": settings.sandbox_account_id})
        rows = [p for p in portfolio.get("positions", []) if p.get("instrumentType") == "bond" and _q(p.get("quantity")) > 0]
        cards = await asyncio.gather(*[_bond(settings, p.get("instrumentUid") or "") for p in rows])
    except Exception:
        return "Не удалось прочитать текущие позиции. Заявка на продажу не подготовлена. Обновите портфель и повторите запрос."
    matches = []
    for row, card in zip(rows, cards):
        if single_ofz_from_portfolio and issuer_name(card.get("name", "")).upper() != "ОФЗ":
            continue
        identifiers = [card.get(k) or "" for k in ("name", "ticker", "isin")]
        if not query or any(query in _name(value)
                            and numbers <= set(re.findall(r"\d+", value)) for value in identifiers):
            matches.append((row, card))
    if single_ofz_from_portfolio and any(not c.get("name") or not c.get("ticker") for c in cards):
        return "Не удалось проверить все выпуски в портфеле. Заявка на продажу не подготовлена."
    if not matches:
        return "В текущем портфеле не нашёл этот выпуск. Продажа не подготовлена. Проверьте название или номер облигации."
    if len(matches) != 1:
        listed = [card.get("name") or "неизвестный выпуск" for _, card in matches]
        names = ", ".join(listed[:12]) + (f" и ещё {len(listed) - 12}" if len(listed) > 12 else "")
        tail = " Чтобы продать всё, напишите «Продай все облигации»." if not query else ""
        return f"Какой выпуск продать: {names}? Укажите название или номер облигации.{tail}"
    row, card = matches[0]
    name = card.get("name")
    if not card.get("ticker") or not card.get("classCode") or not name:
        return "Не удалось проверить реквизиты выпуска. Заявка на продажу не подготовлена."
    held = _q(row.get("quantity"))
    lot = max(int(card.get("lot") or 1), 1)
    amount = held if all_pieces else int(counted.group(1)) if counted.group(1).isdigit() else NUMBER_WORDS[counted.group(1).lower()]
    pieces = amount * lot if counted and counted.group(2).lower().startswith("лот") and not all_pieces else amount
    if pieces <= 0 or pieces > held:
        return f"В портфеле {name}: {held:g} шт. Нельзя продать {pieces:g} шт. Укажите доступное количество."
    if pieces % lot:
        return f"Один лот {name} — {lot} шт. Укажите количество, кратное размеру лота."
    if current_limit and re.search(r"рыночн", rest, re.I):
        return "Выберите одно: рыночная заявка или лимитная по текущей цене спроса."
    problem = await _save_sale(settings, store, card, pieces, lot, limit=current_limit)
    if problem:
        return problem
    return f"Подготовлена продажа: {name} — {pieces:g} шт. Проверьте параметры и нажмите «Подтвердить продажу» в карточке."


async def _save_sale(settings: Settings, store: OrderProposalStore, card: dict, pieces, lot: int, *, limit: bool) -> str | None:
    """Карточка продажи на подтверждение: рыночная, либо лимитная по цене спроса, если клиент так попросил."""

    ticker, class_code, name = card.get("ticker"), card.get("classCode"), card.get("name")
    payload = {"account_id": settings.sandbox_account_id, "instrument_id": f"{ticker}_{class_code}",
               "instrument_name": name, "quantity": int(pieces // lot), "direction": "ORDER_DIRECTION_SELL",
               "order_type": "ORDER_TYPE_MARKET", "environment": "sandbox" if settings.is_sandbox else "production",
               "rationale": f"Продажа {pieces:g} шт. из текущего портфеля по просьбе клиента"}
    if limit:
        try:
            async with TInvestMCPGateway(settings.t_invest_mcp_url, settings.t_invest_token, settings.sandbox_account_id) as gateway:
                book = _decode(await gateway.call("invest_get_orderbook", {"instrumentId": payload["instrument_id"], "depth": 1}))
        except Exception:
            return f"Не удалось получить цену спроса по выпуску {name}. Заявка на продажу не подготовлена."
        bids = book.get("bids") or []
        price = (bids[0].get("price") or {}).get("value") if bids else None
        if not price:
            return f"По выпуску {name} нет цены спроса в стакане. Укажите лимитную цену продажи. Заявка не подготовлена."
        payload.update(order_type="ORDER_TYPE_LIMIT", price=str(price), price_type="PRICE_TYPE_POINT")
    store.save_pending(payload)
    return None


REDUCE = re.compile(r"(?<![а-яё])(сократи\w*|сокращени\w*|уменьши\w*|снизь\w*|срежь\w*)", re.I)


def reduction_share(text: str) -> float | None:
    """Какую часть позиции продать: «вдвое», «на треть», «на 30%»."""

    if re.search(r"вдвое|наполовину|на\s+половину|в\s+два\s+раза|в\s+2\s+раза", text, re.I):
        return 0.5
    if re.search(r"на\s+треть", text, re.I):
        return 1 / 3
    if re.search(r"на\s+четверть", text, re.I):
        return 0.25
    percent = re.search(r"на\s+(\d{1,3})\s*(?:%|процент)", text, re.I)
    return int(percent.group(1)) / 100 if percent and 0 < int(percent.group(1)) <= 100 else None


def is_reduction_request(text: str) -> bool:
    from .security import is_advice_question
    return bool(REDUCE.search(text or "") and reduction_share(text) and not is_advice_question(text)
                and not re.search(r"лимит|максимальн|профил|купон|рейтинг", text, re.I))


async def prepare_reduction(settings: Settings, store: OrderProposalStore, text: str) -> str:
    """Сокращение позиции: количество и сумму считает код по текущей цене и НКД счёта."""

    share = reduction_share(text) or 0
    try:
        portfolio = await _account_read(settings, "GetSandboxPortfolio", {"accountId": settings.sandbox_account_id})
        rows = [p for p in portfolio.get("positions", []) if p.get("instrumentType") == "bond" and _q(p.get("quantity")) > 0]
        cards = await asyncio.gather(*[_bond(settings, p.get("instrumentUid") or "") for p in rows])
    except Exception:
        return "Не удалось прочитать текущие позиции. Заявка на продажу не подготовлена. Обновите портфель и повторите запрос."
    wanted = _name(text)
    matches = [(r, c) for r, c in zip(rows, cards)
               if any(_name(str(c.get(k) or "")) and _name(str(c.get(k) or "")) in wanted for k in ("name", "ticker", "isin"))]
    if not matches:
        stems = [_name(w)[:6] for w in re.findall(r"[А-ЯЁA-Z][а-яёa-z-]{3,}", text)
                 if not REDUCE.fullmatch(w) and w.lower() not in {"подготовь", "план", "сделай", "пожалуйста"}]
        matches = [(r, c) for r, c in zip(rows, cards) if any(s in _name(str(c.get("name") or "")) for s in stems)]
    if not matches:
        return "В текущем портфеле не нашёл этот выпуск. Продажа не подготовлена. Проверьте название или номер облигации."
    if len(matches) != 1:
        names = ", ".join(c.get("name") or "неизвестный выпуск" for _, c in matches[:8])
        return f"Какой выпуск сократить: {names}? Укажите название или номер облигации."
    row, card = matches[0]
    name = card.get("name")
    if not card.get("ticker") or not card.get("classCode") or not name:
        return "Не удалось проверить реквизиты выпуска. Заявка на продажу не подготовлена."
    held = int(_q(row.get("quantity")))
    lot = max(int(card.get("lot") or 1), 1)
    pieces = int(held * share / lot + 1e-9) * lot
    if pieces <= 0:
        return f"В портфеле {name}: {held} шт, лот {lot} шт. Такую часть продать целыми лотами нельзя."
    problem = await _save_sale(settings, store, card, pieces, lot, limit=False)
    if problem:
        return problem
    unit = float(_q(row.get("currentPrice"))) + float(_q(row.get("currentNkd")))
    money = lambda value: f"{value:,.0f}".replace(",", " ") + " ₽"
    return (f"План сокращения {name}: продать {pieces} из {held} шт. Ориентир к зачислению {money(pieces * unit)} "
            f"по текущей цене с НКД, до комиссии и налога. Останется {held - pieces} шт на {money((held - pieces) * unit)}. "
            "Проверьте параметры и нажмите «Подтвердить продажу» в карточке.")
