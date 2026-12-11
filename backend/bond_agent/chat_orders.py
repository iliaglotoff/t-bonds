"""Resolve a single explicit chat order against the verified order form."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from . import order_form
from .limit_purchase import explicit_limit
from .monitor import read_account
from .order_identity import _name
from .orders import SandboxBuyOrder
from .portfolio_builder import _plural
from .purchase import _invalid_pieces, _lots, _pieces, name_query
from .trading import estimate_order, estimated_total_rub, mcp_data

_BUY = r"купи+|куппи(?:те)?|купи(?:те)?|подготовь(?:те)?\s+(?:(?:лимитн\w*|рыночн\w*)\s+)?покупку"
_SELL = r"продай(?:те)?|подготовь(?:те)?\s+(?:(?:лимитн\w*|рыночн\w*)\s+)?продажу"
_COMMAND = re.compile(rf"^\s*(?:пожалуйста[, ]+)?(?P<verb>{_BUY}|{_SELL})\s+(?P<body>.+)$", re.I)
_MARKET = re.compile(r"рыночн", re.I)
_BEST = re.compile(r"лучш(?:ей|ею)\s+цене", re.I)
_LIMIT = re.compile(r"лимит", re.I)


_BOOK_SIDE = re.compile(r"\bпо\s+(?:текущей\s+|лучшей\s+)?цене\s+(спроса|предложения)\b", re.I)
_REVIEW_ONLY = re.compile(r"[.!]\s*(?:перед отправкой покажи (?:карточку|параметры заявки)|покажи карточку до отправки)[.!]?\s*$", re.I)


def _command_text(text: str) -> str:
    return _REVIEW_ONLY.sub("", text.strip()).rstrip(".!")


def matches_chat_order(text: str) -> bool:
    return bool(_COMMAND.fullmatch(_command_text(text))
                and not re.search(r"\b(?:если|когда|затем|после)\b", text, re.I)
                and (_MARKET.search(text) or _BEST.search(text) or explicit_limit(text)
                     or (_LIMIT.search(text) and _BOOK_SIDE.search(text))))


def order_reference(body: str) -> str:
    """Выпуск из команды без режима и цены: «2 лота ОФЗ 26238 лимит по 50%» → «2 лота ОФЗ 26238»."""
    body = _BOOK_SIDE.sub(" ", body)
    body = re.sub(r"\bлимитн\w*\s+(?:заявк\w*|ордер\w*)\b", " ", body, flags=re.I)
    reference = re.sub(r"\s+(?:(?:по\s+)?лимит\w*\s+(?:(?:заявк\w*|ордер\w*)\s+)?)?(?:по\s+)?"
                       r"(?:текущей\s+)?(?:рыночн\w*\s+цене|лучш(?:ей|ею)\s+цене|"
                       r"(?:(?:лимитн\w*\s+)?цен[аеы]\s+)?\d[\d.,]*\s*(?:%|процент\w*|пункт\w*|п\.|₽|руб\w*).*)",
                       " ", body, flags=re.I)
    # «…ОФЗ 26238 лимит» или «лимитом» после цены: слово режима — не часть названия выпуска.
    reference = re.sub(r"\s+(?:по\s+)?лимит\w*(?:\s+(?:заявк\w*|ордер\w*))?(?![а-яё])", " ", reference, flags=re.I)
    return reference


def _exchange_price_error(form: dict, price: Decimal, unit: str) -> str | None:
    if unit == "PRICE_TYPE_CURRENCY":
        nominal = Decimal(str(form.get("nominal_rub") or 0))
        if nominal <= 0:
            return None
        price = price * 100 / nominal
    for key, direction in (("minimum_points", "ниже минимума"), ("maximum_points", "выше максимума")):
        if not form.get(key):
            continue
        boundary = Decimal(form[key])
        if (key == "minimum_points" and price < boundary) or (key == "maximum_points" and price > boundary):
            value = format(boundary.normalize(), "f").replace(".", ",")
            return f"Указанная цена {direction} биржи ({value}% номинала). Укажите другой лимит. Карточка не подготовлена."
    return None


async def prepare_chat_order(settings, store, declaration, text: str) -> str | None:
    match = _COMMAND.fullmatch(_command_text(text))
    if not match:
        return None
    sell = bool(re.fullmatch(_SELL, match["verb"], re.I))
    body = match["body"]
    book_side = _BOOK_SIDE.search(body) if _LIMIT.search(text) else None
    if book_side and (book_side[1].lower() != ("спроса" if sell else "предложения") or explicit_limit(text)):
        return "Уточните один лимит: укажите цену числом или выберите текущую цену " + ("спроса." if sell else "предложения.")
    if sum(bool(regex.search(_BOOK_SIDE.sub("", text))) for regex in (_MARKET, _BEST, _LIMIT)) > 1:
        return "Выберите один режим заявки: лимитная, рыночная или по лучшей цене."
    if re.search(r"\b(?:лот\w*|шт\.?|бумаг\w*)\b.*\bи\s+\d+\s+(?:лот\w*|шт\.?|бумаг\w*)", body, re.I):
        return "Укажите один выпуск и одно количество в каждой команде."
    normalized = re.sub(r"\bодного\b", "один", body, flags=re.I)
    lots, pieces = _lots(normalized), _pieces(normalized)
    if _invalid_pieces(normalized) or not (lots or pieces):
        return "Укажите целое положительное количество лотов или штук для новой заявки."
    limit = explicit_limit(text)
    if _LIMIT.search(text) and not book_side and limit is None:
        return "Укажите выпуск и лимитную цену в процентах от номинала или в рублях."
    mode = "ORDER_TYPE_LIMIT" if limit or book_side else "ORDER_TYPE_BESTPRICE" if _BEST.search(text) else "ORDER_TYPE_MARKET"
    if not settings.sandbox_account_id:
        return "Сначала выберите счёт, на котором нужно подготовить заявку."
    if not settings.is_sandbox and not settings.allow_production_trading:
        return "Торговля на реальном счёте не разрешена на сервере."

    # Keep the instrument reference unchanged until it has been resolved in the catalogue.
    reference = order_reference(normalized)
    identity = re.search(r"\b(?:[A-Z0-9]+_[A-Z0-9]+|(?:RU|SU)[A-Z0-9]{10})\b", reference, re.I)
    query = identity[0].upper() if identity else name_query(reference)
    if not query or re.fullmatch(r"офз|бумаг\w*|облигаци\w*", query, re.I):
        return "Укажите точный выпуск или тикер облигации."
    from .purchase import non_bond_asset
    if non_bond_asset(query):
        return None
    from .instructions import blocked_sector
    if not sell and declaration is not None:
        sector = blocked_sector(query, declaration)
        if sector:
            return f"В вашем профиле исключена отрасль «{sector}». Покупка не подготовлена."
        if declaration.max_gov_share_pct == 0 and query.lower().startswith(("офз", "su")):
            return "В вашем профиле включено «Без ОФЗ». Покупка не подготовлена."

    try:
        account = await read_account(settings, settings.sandbox_account_id)
        if sell:
            target = _name(query)
            candidates = [{"id": h.instrument_id, "name": h.name} for h in account.holdings
                          if h.instrument_id and h.known and any(target == _name(v)
                              for v in (h.name, h.isin, h.instrument_id, h.instrument_id.split("_")[0]))]
        else:
            candidates = await order_form.search(settings, query.split("_")[0])
            exact = [row for row in candidates if _name(query) in {
                _name(row["name"]), _name(row["isin"]), _name(row["id"]), _name(row["id"].split("_")[0])}]
            if identity or re.search(r"\bофз\s*\d{5}\b", query, re.I):
                candidates = exact
            else:
                candidates = exact or candidates
        if not candidates:
            return "Указанный выпуск не найден в портфеле." if sell else "Не нашёл указанный выпуск в каталоге T‑Invest."
        if len(candidates) != 1:
            return "Какой выпуск выбрать? " + ", ".join(row["name"] for row in candidates[:6]) + "."
        candidate, = candidates
        if not sell and declaration is not None:
            sector = blocked_sector(candidate["name"], declaration)
            if sector:
                return f"В вашем профиле исключена отрасль «{sector}». Покупка не подготовлена."
            if declaration.max_gov_share_pct == 0 and candidate["id"].startswith("SU"):
                return "В вашем профиле включено «Без ОФЗ». Покупка не подготовлена."
        direction = "ORDER_DIRECTION_SELL" if sell else "ORDER_DIRECTION_BUY"
        form = await order_form.form(settings, candidate["id"], direction, include_price_limits=True)
        if book_side:
            try:
                quoted = datetime.fromisoformat((form.get("quoted_at") or "").replace("Z", "+00:00"))
                age = datetime.now(timezone.utc) - quoted
            except (TypeError, ValueError):
                age = None
            if not form.get("suggested_price") or age is None or not timedelta(0) <= age <= timedelta(minutes=5):
                return "Свежей котировки в стакане нет. Обновите цену или укажите свой лимит. Карточка не подготовлена."
            limit = (Decimal(form["suggested_price"]), "PRICE_TYPE_POINT")
        if limit:
            price_error = _exchange_price_error(form, *limit)
            if price_error:
                return price_error
        lot = form["lot_size"]
        if pieces is not None and pieces % lot:
            return f"Размер лота {lot} шт. Укажите количество, кратное размеру лота."
        quantity = lots or pieces // lot
        available = form["available_lots"]
        if sell:
            held = next(h for h in account.holdings if h.instrument_id == candidate["id"])
            available = held.lots if available is None else min(held.lots, available)
        if quantity > 1_000_000 or (available is not None and quantity > available and (sell or not limit)):
            return f"Запрошено {quantity} лот. Доступно {available if available is not None else 'до 1 000 000'}."
        order = SandboxBuyOrder(account_id=settings.sandbox_account_id, instrument_id=candidate["id"],
            instrument_name=form["instrument"]["name"], quantity=quantity, direction=direction, order_type=mode,
            price=limit[0] if limit else None, price_type=limit[1] if limit else "PRICE_TYPE_CURRENCY",
            environment="sandbox" if settings.is_sandbox else "production",
            rationale="Черновик по выпуску, количеству и режиму, явно указанным в чате.")
        total = None
        if limit:
            estimate = await estimate_order(settings, order)
            limit_lots = order_form._lots(mcp_data(estimate.get("maxLots") or {}), sell)
            if limit_lots is not None and quantity > limit_lots:
                return f"По указанной лимитной цене доступно {limit_lots} лот. Уменьшите количество."
            total = estimated_total_rub(estimate.get("orderPrice") or {})
            if total is None:
                return "Брокер не вернул итог предварительного расчёта. Заявка не подготовлена."
            if not sell and total > account.cash:
                return "Для покупки по этой цене недостаточно свободных денег. Уменьшите количество или лимит."
        elif not sell and (available is None or available < quantity):
            return "Не удалось подтвердить, что на счёте хватит денег на указанное количество. Заявка не подготовлена."
        else:
            # Рыночная и «по лучшей цене»: сумма не фиксируется, но ориентир по стакану клиент видит до подтверждения.
            try:
                total = estimated_total_rub((await estimate_order(settings, order)).get("orderPrice") or {})
            except Exception:  # noqa: BLE001 — без ориентира карточка всё равно проверит цену перед отправкой
                total = None
    except (ValueError, PermissionError) as exc:
        # Only known, user-facing validations originate in the form. Do not forward provider data.
        note = str(exc)
        if note.startswith(("Доступно к продаже", "Эта облигация недоступна", "Сейчас форма поддерживает")):
            return note
        return "Не удалось проверить параметры заявки у T‑Invest. Карточка не подготовлена. Проверьте выпуск, цену и количество."
    except Exception:
        return "T‑Invest не ответил при проверке заявки. Карточка не подготовлена. Повторите после обновления данных."
    current = store.get()
    if current and current.status == "submitting":
        return "Предыдущая заявка ещё отправляется. Дождитесь её статуса и повторите запрос."
    store.save_pending(order.model_dump())
    side = "продажа" if sell else "покупка"
    label = {"ORDER_TYPE_LIMIT": "лимитная", "ORDER_TYPE_BESTPRICE": "по лучшей цене", "ORDER_TYPE_MARKET": "рыночная"}[mode]
    details = ""
    if not limit and total is not None:
        details = (f" Ориентир по лучшей цене в стакане сейчас — {format(total, ',.2f').replace(',', ' ').replace('.', ',')} ₽; "
                   "точная сумма станет известна при исполнении.")
    if limit:
        unit = "% номинала" if limit[1] == "PRICE_TYPE_POINT" else " ₽"
        price_text = format(limit[0].normalize(), "f").replace(".", ",")
        details = f" Лимит {price_text}{unit}. Предварительный расчёт брокера — {format(total, ',.2f').replace(',', ' ').replace('.', ',')} ₽."
        market = Decimal(str(form.get("suggested_price") or 0))
        if limit[1] == "PRICE_TYPE_POINT" and market > 0:
            # Цена далеко от стакана: заявка не исполнится сразу и будет висеть, блокируя деньги или бумаги.
            gap = (market - limit[0]) / market * 100 if not sell else (limit[0] - market) / market * 100
            if gap >= 5:
                where = "предложения" if not sell else "спроса"
                market_text = format(market.normalize(), "f").replace(".", ",")
                details += (f" Это на {gap:.0f}% {'ниже' if not sell else 'выше'} текущей цены {where} "
                            f"({market_text}%) — заявка, скорее всего, не исполнится сразу и останется активной.")
    return (f"Подготовлена заявка: {side} {order.instrument_name}, {_plural(quantity, ('лот', 'лота', 'лотов'))}, "
            f"режим — {label}.{details} Нажмите «Подтвердить» в карточке, чтобы отправить заявку.")
