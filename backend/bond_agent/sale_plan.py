"""Prepare an explicitly requested sale of every bond; never submit trades."""
from __future__ import annotations

import re
from decimal import Decimal

from .concurrency import bounded_map
from .monitor import read_account
from .monitor_store import EventAction, MonitorEvent, MonitorStore, utc_now
from .rebalance import signature
from .security import is_advice_question
from .trading import limit_price_for


_ENGLISH_BULK_SALE = re.compile(
    r"(?:please )?sell (?:all (?:the )?bonds"
    r"(?: (?:in|from) (?:my|the) portfolio)?|(?:my|the) (?:entire|whole) portfolio)[.!]?"
)
_PORTFOLIO_TYPOS = re.compile(r"\b(?:портыель|портфль|портфел)\b")


def is_all_bonds_sale(text: str) -> bool:
    query = ' '.join(text.lower().replace('ё', 'е').split())
    if _ENGLISH_BULK_SALE.fullmatch(query):
        return True
    # OFZ-only commands are narrower than the entire bond portfolio.
    query = _PORTFOLIO_TYPOS.sub('портфель', query)
    if is_advice_question(text) or re.search(r'\b(?:не|отмени|отмена)\s+(?:прода\w*|готов\w*|заяв\w*)', query):
        return False
    # «Продай всё» без названия выпуска — весь портфель облигаций; карточка всё равно ждёт подтверждения.
    if re.fullmatch(r'(?:пожалуйста[, ]+)?продай(?:те)? (?:все|всех)(?: пожалуйста)?[ .!]*', query):
        return True
    intent = bool(re.search(r'продай\w*|на продажу|продать|подготов\w*\s+(?:лимитн\w*\s+)?продажу', query)
                  and re.search(r'\b(?:всех|все|весь)\b', query)
                  and re.search(r'облигац|бумаг|портфел', query))
    # Named issuers, exclusions, and conditions must never expand to the entire account.
    rest = re.sub(r'\b(?:подготов\w*|создай\w*|оформи\w*|продай\w*|продать|продаж\w*|'
                  r'лимитн\w*|заявк\w*|ордер\w*|всех|все|весь|мои|моих|моего|мой|'
                  r'облигац\w*|бумаг\w*|портфел\w*|из|по|на|в|счет\w*|счёт\w*|'
                  r'текущ\w*|лучш\w*|цен\w*|спрос\w*|перед|отправк\w*|отправл\w*|'
                  r'покаж\w*|параметр\w*|кажд\w*|пожалуйста|мне|я|хочу|сейчас)\b', '', query)
    return intent and not re.search(r'\w', rest)


def is_ambiguous_sale_reference(text: str) -> bool:
    query = ' '.join(text.lower().replace('ё', 'е').split()).rstrip(' .!')
    if re.fullmatch(r"(?:подготовь продажу|продай) (?:одного лота|один лот|1 лот) (?:бумаги|облигации) из (?:моего )?(?:счета|портфеля)", query):
        return True
    if re.fullmatch(r"(?:подготовь продажу|продай(?:те)?) (?:одну )?(?:бумагу|облигацию) (?:из|в) (?:моего |моем )?(?:счета|портфеля|портфеле)", query):
        return True
    return bool(re.fullmatch(r'(?:please )?sell (?:this|it|this bond)|продай(?:те)? (?:это|ее|его|эту облигацию)', query))


def is_sale_error_question(text: str) -> bool:
    query = ' '.join(text.lower().replace('ё', 'е').split()).rstrip(' .?!')
    return bool(re.fullmatch(r'како[йя] ошибк[аи]|что за ошибка|какая была ошибка|what (?:was the |is the )?error', query))


def sale_error_explanation(text: str, messages: list[dict]) -> str | None:
    if not is_sale_error_question(text):
        return None
    last = messages[-1] if messages else {}
    if last.get('me') is not False:
        return None
    for event in reversed(last.get('events') or []):
        if event.get('status') != 'error':
            continue
        tool = event.get('tool')
        detail = event.get('detail') or ''
        if tool == 'prepare_trade_order' and '404' in detail and 'BondBy' in detail:
            return ('T‑Invest не нашёл выпуск по идентификатору, который агент передал при подготовке. '
                    'Заявка не была создана и не отправлялась. Выпуск нужно выбрать по текущим позициям счёта.')
        if tool == 'prepare_trade_order':
            return ('Проверка реквизитов или количества при подготовке заявки завершилась ошибкой. '
                    'Заявка из этой попытки не отправлялась.')
        if event.get('id') in {'sale-plan', 'simple-sale'} and tool == 'portfolio_check' and isinstance(last.get('text'), str):
            return last['text']
    return None


def sale_followup(conversation) -> str | None:
    """Recover the explicit sale request when a customer reports a missing card."""
    latest = conversation[-1].get('content', '') if conversation else ''
    if not re.search(r'нет кнопк|не вижу.*кнопк|где.*(?:кнопк|карточк)|кнопк\w*.*нет', latest, re.I):
        return None
    for message in reversed(conversation[:-1][-6:]):
        if message.get('role') != 'user':
            continue
        text = message.get('content', '')
        if is_all_bonds_sale(text):
            return text
        if re.search(r'купи|подбери|собери|отмени|продай|\b(?:sell|buy|cancel)\b', text, re.I):
            return None
    return None


# Released iOS clients send these prompts as ordinary chat messages.
_RETRY_QUOTES = re.compile(
    r"(?:повтори(?:те|ть)?|обнови(?:те)?|перепроверь(?:те)?) (?:получение )?котиров(?:ки|ок)"
    r"(?: (?:по (?:всем )?выпускам (?:моего )?портфеля|в (?:моем )?портфеле))?"
    r"(?:[, ]+и (?P<resume>продолжи(?:те)? (?:подготовку продажи|готовить продажу)))?"
)


def quote_action(text: str) -> str | None:
    query = " ".join(text.casefold().replace("ё", "е").split()).strip(" .!")
    if match := _RETRY_QUOTES.fullmatch(query):
        return "resume" if match.group("resume") else "quotes"
    if query == "покажи текущие котировки по всем выпускам перед продажей":
        return "quotes"
    if query == "покажи выпуски в моем портфеле, чтобы выбрать, что продать":
        return "positions"
    if query == "остановись, ничего не готовь":
        return "stop"
    return None


def prior_sale_scope(conversation) -> str | None:
    for message in reversed(conversation[:-1]):
        if message.get("role") != "user":
            continue
        text = message["content"]
        if quote_action(text) in {"resume", "quotes"}:
            continue
        return text if is_all_bonds_sale(text) or re.match(r"^\s*продай(?:те)?\s", text, re.I) else None
    return None


async def _holding_bids(settings, holdings):
    async def bid(holding):
        if not holding.instrument_id:
            return None
        try:
            return await limit_price_for(settings, holding.instrument_id, "sell")
        except Exception:
            return None
    return await bounded_map(bid, holdings, limit=3)


async def show_sale_positions(settings, *, quotes: bool) -> str:
    if not settings.sandbox_account_id:
        return "Сначала выберите счёт в профиле."
    try:
        account = await read_account(settings, settings.sandbox_account_id)
    except Exception:
        return "Не удалось прочитать позиции выбранного счёта."
    if not account.holdings:
        return ("На выбранном счёте нет облигаций." if account.complete
                else "Не удалось проверить состав портфеля.")
    lines = ["Облигации выбранного счёта:"]
    bids = await _holding_bids(settings, account.holdings) if quotes else []
    for i, holding in enumerate(account.holdings):
        line = f"• {holding.name or 'Выпуск без названия'} — {holding.quantity} шт."
        if quotes:
            line += f", спрос {bids[i]:g}% номинала" if bids[i] is not None else ", цена спроса недоступна"
        lines.append(line)
    if not account.complete:
        lines.append("Список позиций неполный.")
    lines.append("Что продавать? Укажите выпуск и количество либо выберите все облигации.")
    return "\n".join(lines)


async def prepare_all_bonds_sale(settings) -> tuple[str, dict | None]:
    account_id = settings.sandbox_account_id
    if not account_id:
        return 'Сначала выберите счёт в профиле.', None
    try:
        account = await read_account(settings, account_id)
    except Exception:
        return 'Не удалось прочитать текущие позиции. План продажи не подготовлен. Повторите после обновления портфеля.', None
    if not account.complete or any(not h.instrument_id or h.lot <= 0 or h.quantity <= 0 or h.quantity % h.lot for h in account.holdings):
        return 'Не удалось проверить реквизиты и количество всех облигаций. План продажи не подготовлен.', None
    if not account.holdings:
        return 'На выбранном счёте нет облигаций для продажи.', None
    store = MonitorStore(settings.monitor_path, settings.order_audit_path)
    stamp = signature(settings, account)
    for event in store.open_events(account_id).values():
        if event.kind != 'rebalance' or event.subject != 'sale_all':
            continue
        if event.status != 'new':
            return 'Предыдущая отправка продаж требует проверки. Проверьте активные заявки; повторно их не отправляю.', {'account_id': account_id, 'event': event.public()}
        if event.portfolio_signature == stamp and (utc_now()-event.created_at).total_seconds() < 300:
            return 'План продажи уже подготовлен. Проверьте параметры в карточке и подтвердите продажу.', {'account_id': account_id, 'event': event.public()}
        event.status = 'dismissed'
        store.save_event(event, 'sale_plan_stale')
    def prepare(holding, price):
        return EventAction(side='sell', name=holding.name, instrument_id=holding.instrument_id,
            quantity=holding.quantity, lots=holding.quantity//holding.lot,
            # Выручка с НКД: покупатель доплачивает его продавцу (ручной тест 3 декабря 2026: в карточке
            # 29 919 ₽, пришло 30 317 ₽).
            amount_rub=float(((price * (holding.nominal or Decimal(0)) / 100 + holding.accrued) * holding.quantity)
                             .quantize(Decimal('0.01'))),
            logo=holding.logo, logo_color=holding.logo_color, limit_price_pct=price,
            message=f'Лимит: не ниже {format(price, "g").replace(".", ",")}% номинала · до конца дня')
    try:
        if any(h.nominal_currency != "rub" for h in account.holdings):
            return 'В портфеле есть выпуски с валютным номиналом. Нужен отдельный расчёт в валюте выпуска; общий рублёвый план не подготовлен.', None
        if any(h.nominal is None or h.nominal <= 0 for h in account.holdings):
            return 'Не удалось проверить номинал всех выпусков. План продажи не подготовлен.', None
        bids = await _holding_bids(settings, account.holdings)
        missing = [holding.name for holding, bid in zip(account.holdings, bids) if bid is None]
        if missing:
            return ('Не удалось проверить цену спроса: ' + ', '.join(missing)
                    + '. План продажи не подготовлен; заявки не отправлялись.'), None
        actions = [prepare(holding, bid) for holding, bid in zip(account.holdings, bids)]
        checked = await read_account(settings, account_id)
        if not checked.complete or signature(settings, checked) != stamp:
            return 'Портфель изменился во время расчёта. Повторите запрос — продажи не подготовлены.', None
    except Exception:
        return 'Не удалось перепроверить портфель и параметры продажи. План продажи не подготовлен.', None
    text = ('Лимитные заявки на продажу всех облигаций выбранного счёта. Суммы — по лимитной цене с НКД, '
            'без комиссии. Исполнение зависит от рынка. Лимитные цены после подтверждения не снижаются.')
    event = MonitorEvent(kind='rebalance', title='План продажи облигаций', text=text, status='new',
        account_id=account_id, subject='sale_all', actions=actions, portfolio_signature=stamp,
        environment='sandbox' if settings.is_sandbox else 'production', before_cash=float(account.cash),
        before_max_issuer_pct=max((s['share_pct'] for s in account.shares() if not s['gov']), default=0))
    store.group_rebalance(event)
    return ('Подготовлен план продажи. Проверьте количество и лимитную цену каждого выпуска в карточке ниже. '
            'Заявки будут отправлены только после подтверждения.'), {'account_id': account_id, 'event': event.public()}
