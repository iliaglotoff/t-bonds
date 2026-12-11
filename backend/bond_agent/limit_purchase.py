"""Bind an explicit customer limit to a previously reviewed single-issue purchase."""
from __future__ import annotations

import asyncio
import re
from decimal import Decimal, InvalidOperation

from .basket import Basket, BasketStore
from .orders import OrderProposalStore, SandboxBuyOrder
from .trading import estimate_order, estimated_total_rub


_PRICE_UNIT = r'(\d+(?:[.,]\d+)?)\s*(%|процент\w*|пункт\w*|п\.|₽|руб\w*)'


def explicit_limit(text: str) -> tuple[Decimal, str] | None:
    """Точная цена клиента: «лимит по 50%», «по лимиту 99,5 процента», «лимит 101%», «по цене 98% от номинала».

    Без слова «лимит» ценой считаем только «по цене N» — «по 5000 рублей» бывает суммой покупки.
    """
    if re.search(r'лимит', text, re.I):
        match = re.search(rf'(?:цена|цене|по|лимит\w*)\s+(?:лимиту\s+|цене\s+)?{_PRICE_UNIT}', text, re.I)
    else:
        match = re.search(rf'(?<![а-яё])(?:по\s+)?цен[аеуы]\s+{_PRICE_UNIT}', text, re.I)
    if not match:
        return None
    match = re.search(_PRICE_UNIT, match[0], re.I)
    return Decimal(match[1].replace(',', '.')), 'PRICE_TYPE_POINT' if re.match(r'%|процент|пункт|п\.',match[2],re.I) else 'PRICE_TYPE_CURRENCY'


def validate_customer_limit(text: str, args: dict) -> None:
    limit = explicit_limit(text)
    if limit is None:
        return
    try:
        actual = Decimal(str(args.get('price')))
    except InvalidOperation:
        actual = None
    if args.get('order_type') != 'ORDER_TYPE_LIMIT' or actual != limit[0] or args.get('price_type', 'PRICE_TYPE_CURRENCY') != limit[1]:
        raise ValueError(f'Сохраните указанную клиентом лимитную цену {limit[0]} и единицу {limit[1]}; не подменяйте их котировкой.')


async def prepare_from_basket(settings, store: OrderProposalStore, basket: Basket, text: str, *, confirmed_scope: bool = False) -> str | None:
    limit = explicit_limit(text)
    if limit is None:
        return None
    # Only a pure execution-mode follow-up may borrow the previous basket.
    rest = re.sub(r'(?:цена|цене|по)\s+\d+(?:[.,]\d+)?\s*(?:%|процент\w*|пункт\w*|п\.|₽|руб\w*)', ' ', text, flags=re.I)
    rest = re.sub(r'\b(?:купи|покупай|по|лимит\w*|чуть|выше|ниже|рынка|номинала)\b', ' ', rest, flags=re.I)
    if re.search(r'\w', rest):
        return None
    if not confirmed_scope:
        return 'Уточните выпуск и количество для лимитной покупки. Старую корзину от другого обсуждения использовать не буду.'
    if len(basket.legs) != 1 or any(leg.status == 'submitted' for leg in basket.legs):
        return 'Укажите выпуск, количество и лимитную цену для каждой новой заявки. Отправленные покупки повторять не буду.'
    leg = basket.legs[0]
    order = SandboxBuyOrder(account_id=basket.account_id, instrument_id=leg.instrument_id,
        instrument_name=leg.name, quantity=leg.lots, direction='ORDER_DIRECTION_BUY', order_type='ORDER_TYPE_LIMIT',
        price=limit[0], price_type=limit[1], environment=basket.environment,
        rationale='Лимитная покупка по точной цене, указанной клиентом')
    for attempt in range(2):
        try:
            # Retrying this read cannot send an order. Bound slow MCP calls so
            # preparation does not leave the conversation busy for minutes.
            estimate = await asyncio.wait_for(estimate_order(settings, order), timeout=12)
            total = estimated_total_rub(estimate.get('orderPrice') or {})
            break
        except Exception:
            if attempt:
                return 'Не удалось проверить стоимость лимитной покупки. Новая заявка не подготовлена; повторите после обновления данных.'
    if total is None:
        return 'Брокер не вернул итоговую стоимость. Лимитная заявка не подготовлена.'
    if total > min(Decimal(str(basket.budget_rub)), Decimal(str(basket.cash_rub))):
        return 'По этой лимитной цене покупка превышает ранее указанный бюджет или остаток. Уточните сумму; новая заявка не подготовлена.'
    store.save_pending(order.model_dump())
    basket.status = 'cancelled'
    BasketStore(settings.basket_path, settings.order_audit_path).save(basket, 'basket_replaced_by_limit')
    unit = '% номинала' if limit[1] == 'PRICE_TYPE_POINT' else ' ₽'
    price = format(limit[0].normalize(), 'f').replace('.', ',') if hasattr(limit[0], 'normalize') else str(limit[0]).replace('.', ',')
    return f'Подготовлена лимитная покупка: {leg.name} — {leg.quantity} шт. Лимит: {price}{unit}. Проверьте параметры и нажмите «Подтвердить покупку» в карточке.'
