"""Portfolio chat reports. These handlers can read broker data and calculate, without creating drafts."""
from __future__ import annotations

from datetime import date, timedelta

from .concurrency import bounded_map
from .config import Settings
from .declaration import DeclarationStore, InvestmentDeclaration
from .invest_read import read
from .monitor import Account, Holding, read_account
from .portfolio_view import _q
from .rebalance_policy import make_rebalance_decision
from .rebalance_sources import RebalanceDataUnavailable, load_rebalance_inputs, market_today
from .rebalance_summary import money, percent


COMMANDS = {
    "/portfolio_review": "Состав облигаций и доли эмитентов",
    "/payout_calendar": "Купоны на ближайшие 90 дней",
    "/rebalance_check": "Проверка ребалансировки без создания заявок",
}


def command_menu() -> str:
    return "Доступные команды\n\n" + "\n".join(f"- `{key}` — {title}" for key, title in COMMANDS.items())


def portfolio_review(account: Account, profile: InvestmentDeclaration | None) -> str:
    if any(h.nominal_currency != "rub" for h in account.holdings):
        lines = [f"**Облигации на счёте**. Денежная часть — {money(account.cash)}."]
        lines.extend(f"• {h.name} — {h.quantity} шт." for h in account.holdings)
        lines.append("Для оценки долей в рублях нужны курсы валют выпусков.")
        return "\n".join(lines)
    lines = [f"**Облигации и деньги** — {money(account.total)}. Денежная часть — {money(account.cash)}."]
    if not account.holdings:
        return lines[0] + "\n\nНа выбранном счёте нет облигаций."
    lines.extend(f"• {h.name} — {h.quantity} шт., {money(h.value)}" for h in account.holdings)
    lines.append("\n**Доли эмитентов в облигациях и деньгах**")
    limit = profile.max_issuer_share_pct if profile and profile.confirmed else None
    for row in account.shares(limit):
        warning = f" — выше лимита {percent(limit)}" if row["over_limit"] else ""
        lines.append(f"• {row['name']} — {percent(row['share_pct'])}{warning}")
    return "\n".join(lines)


async def coupon_schedule(settings: Settings, holdings: list[Holding], today: date, until: date):
    """Купоны по текущему количеству бумаг: строки (дата, позиция, сумма или None, валюта) и позиции без графика."""

    async def coupons(holding: Holding):
        try:
            response = await read(settings, "InstrumentsService", "GetBondCoupons", {
                "instrumentId": holding.uid or holding.instrument_id,
                "from": f"{today}T00:00:00Z", "to": f"{until}T23:59:59Z",
            })
            rows = response.get("events")
            if not isinstance(rows, list):
                return None
            payments = {}
            for row in rows:
                day = date.fromisoformat(row["couponDate"][:10])
                if today <= day <= until:
                    value = row.get("payOneBond") or {}
                    amount = _q(value) * holding.quantity
                    currency = str(value.get("currency") or "").upper()
                    payments[(day, row.get("couponNumber"))] = (
                        day, holding, amount if amount > 0 and currency else None, currency)
            return list(payments.values())
        except Exception:
            return None  # Report missing schedules independently from known empty ones.

    schedules = await bounded_map(coupons, holdings, limit=4)
    rows = sorted((row for schedule in schedules if schedule is not None for row in schedule),
                  key=lambda row: (row[0], row[1].name))
    missing = [h for h, schedule in zip(holdings, schedules) if schedule is None]
    return rows, missing


async def payout_calendar(settings: Settings, account: Account, today: date) -> str:
    if not account.holdings:
        return "На выбранном счёте нет облигаций для календаря купонов."
    until = today + timedelta(days=89)
    rows, missing = await coupon_schedule(settings, account.holdings, today, until)
    lines = [f"**Календарь купонов** с {today:%d.%m.%Y} по {until:%d.%m.%Y} по текущему количеству бумаг, до налога."]
    for day, holding, amount, currency in rows:
        label = (f"{amount:,.2f} {currency}".replace(",", " ").replace(".", ",")
                 if amount is not None else "сумма пока неизвестна")
        lines.append(f"• {day:%d.%m.%Y} — {holding.name}, {label}")
    if not rows and len(missing) < len(account.holdings):
        lines.append("В полученных графиках купонных выплат на этот период нет.")
    if missing:
        lines.append("График недоступен для выпусков: " + ", ".join(h.name for h in missing) + ".")
    return "\n".join(lines)


async def portfolio_command(settings: Settings, command: str) -> str:
    if command not in COMMANDS:
        return command_menu()
    if not settings.sandbox_account_id:
        return "Сначала выберите счёт в профиле."
    profile = DeclarationStore(settings.declaration_path).get() if command != "/payout_calendar" else None
    if command == "/rebalance_check" and (profile is None or not profile.confirmed):
        return "Для проверки ребалансировки сначала подтвердите инвестиционный профиль."
    account = await read_account(settings, settings.sandbox_account_id)
    if not account.complete:
        return "Получены данные только по части позиций. Повторите проверку после обновления счёта."
    if command == "/payout_calendar":
        return await payout_calendar(settings, account, market_today())
    if command == "/portfolio_review":
        return portfolio_review(account, profile)

    if any(h.nominal_currency != "rub" for h in account.holdings):
        return "Для проверки долей в смешанном валютном портфеле нужна единая рублёвая оценка."
    try:
        inputs = await load_rebalance_inputs(settings, account, profile)
    except RebalanceDataUnavailable as exc:
        return str(exc)
    decision = make_rebalance_decision(account, profile, inputs.bonds, reserved=inputs.reserved)
    decision.warnings.extend(inputs.warnings)
    lines = [decision.purpose + "." if decision.actions else "По текущим данным подходящих сделок нет."]
    for action in decision.actions:
        side = "Покупка" if action.side == "buy" else "Продажа"
        row = f"{side} — {action.name}, {action.lots} лот., {money(action.amount_rub)}."
        if decision.stage == "risk" and action.message:
            row += " " + action.message
        elif action.limit_price_pct is not None:
            bound = "не выше" if action.side == "buy" else "не ниже"
            price = format(action.limit_price_pct, "f").replace(".", ",")
            row += f" Лимит {bound} {price}% номинала."
        lines.append(row)
    if decision.actions:
        lines.append(f"Резерв — {money(decision.reserve_rub)}. Расходы около {money(decision.estimated_cost_rub)}.")
    if decision.stage == "risk":
        lines.extend(decision.notes)
    lines.extend(dict.fromkeys(decision.warnings))
    return "**Проверка ребалансировки**\n\n" + "\n".join(f"- {line}" for line in lines)
