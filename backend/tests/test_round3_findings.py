"""Регрессии по третьему раунду ручных тестов в песочнице (03.12.2026)."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from bond_agent.agent import _lots_text, grounded_model_reply
from bond_agent.bond_news import NewsFeed, news_answer
from bond_agent.chat_order_history import coupon_income, coupon_income_intent
from bond_agent.declaration import DeclarationStore, Instruction, InvestmentDeclaration
from bond_agent.order_form import price_corridor
from bond_agent.portfolio_analytics import is_profile_compliance_request
from bond_agent.purchase import repeat_legs_for
from bond_agent.trading import TradeRejected, friendly_trade_error


def _money(units: int, nano: int = 0) -> dict:
    return {"units": str(units), "nano": nano, "currency": "rub"}


def test_sector_instruction_stays_in_profile_and_leaves_with_questionnaire(tmp_path):
    rule = Instruction(text="Не покупать отрасль: Банки", kind="sector")
    assert InvestmentDeclaration(instructions=[rule]).excluded_sectors == ["банки"]

    store = DeclarationStore(tmp_path / "declaration.json")
    store.save_draft({"instructions": [rule.model_dump(mode="json")], "excluded_sectors": ["банки"]})
    saved = store.save_draft({"excluded_sectors": []})
    assert saved.excluded_sectors == []
    assert not [i for i in saved.instructions if i.kind == "sector"]


def test_repeat_same_amount_keeps_only_named_issue():
    legs = [SimpleNamespace(name="ОФЗ 26232"), SimpleNamespace(name="ОФЗ 26207"), SimpleNamespace(name="РусГидро БО-П13")]
    assert [leg.name for leg in repeat_legs_for("ОФЗ 26232", legs)] == ["ОФЗ 26232"]
    assert [leg.name for leg in repeat_legs_for("русгидро", legs)] == ["РусГидро БО-П13"]
    assert repeat_legs_for("ОФЗ 26238", legs) == []


def _article(title: str, bonds: list | None = None) -> dict:
    return {"title": title, "summary": "", "source": "Московская биржа", "url": "https://www.moex.com/n1",
            "published_at": datetime.now(timezone.utc).isoformat(), "bonds": bonds or [], "topic": ""}


def test_news_for_my_bonds_skips_exchange_feed():
    feed = NewsFeed(articles=[_article("Итоги выпуска биржевых облигаций Банк ВТБ")], sources=[{"available": True}])
    assert "вашего портфеля" in news_answer(feed, "Новости по моим облигациям")


def test_issuer_risk_question_does_not_match_every_issuer_notice():
    feed = NewsFeed(articles=[_article("Эмитент: Атомный энергопромышленный комплекс. Регистрация выпуска")],
                    sources=[{"available": True}])
    answer = news_answer(feed, "Разбери риск по ЭнергоТехСервис 001P-09: что произошло, что с рейтингом и новостями эмитента")
    assert "не найдено" in answer
    assert "Пульс" not in answer


def test_lot_plural():
    assert [_lots_text(n) for n in (1, 3, 5, 11, 22)] == ["1 лот", "3 лота", "5 лотов", "11 лотов", "22 лота"]


def test_unsaved_profile_change_is_not_claimed():
    claim = "Изменение подготовлено: минимальный рейтинг А. Подтвердите его в «Мой профиль»."
    assert grounded_model_reply(claim, tool_error_observed=False, profile_saved=False).startswith("Профиль не изменён")
    assert not grounded_model_reply(claim, tool_error_observed=False, profile_saved=True).startswith("Профиль не изменён")


def test_exchange_corridor_rejection_is_explained_in_russian():
    error = TradeRejected("PostOrder", "30081 price is outside the limits")
    assert friendly_trade_error(error).startswith("Цена вне допустимого")


def test_price_corridor_from_order_book():
    book = {"limitDown": _money(47, 500_000_000), "limitUp": _money(53)}
    assert price_corridor(book) == (Decimal("47.5"), Decimal("53"))
    assert price_corridor({"limitDown": _money(0), "limitUp": _money(0)}) is None


def test_received_coupons_come_from_operations_not_holdings():
    assert coupon_income_intent("Сколько я заработал на купонах")
    assert not coupon_income_intent("Когда ближайший купон")
    assert not coupon_income_intent("Сколько я получу купонов за год")
    day = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    calls: list[tuple[str, dict]] = []

    def reader(operations):
        async def read(settings, method, payload):
            calls.append((method, payload))
            return {"items": operations, "hasNext": False}
        return read

    settings = SimpleNamespace(sandbox_account_id="acc")
    operations = [
        {"operationType": "OPERATION_TYPE_COUPON", "payment": _money(150, 500_000_000), "date": day, "name": "ОФЗ 26238"},
        {"operationType": "OPERATION_TYPE_BOND_TAX", "payment": _money(-19, -570_000_000), "date": day},
        {"operationType": "OPERATION_TYPE_BUY", "payment": _money(-1000), "date": day, "name": "ОФЗ 26238"},
    ]
    answer = asyncio.run(coupon_income(settings, "сколько я заработал на купонах", reader(operations)))
    assert "150,50 ₽ (1 выплата)" in answer and "19,57 ₽" in answer and "130,93 ₽" in answer
    # Прямое чтение операций: MCP-инструмент не фильтрует типы и обрезает длинную историю.
    assert calls[0][0] == "GetSandboxOperationsByCursor" and calls[0][1]["accountId"] == "acc"
    assert calls[0][1]["from"].endswith("Z")
    empty = asyncio.run(coupon_income(settings, "сколько купонов пришло", reader([])))
    assert "не поступало" in empty


def test_profile_compliance_is_answered_by_code():
    assert is_profile_compliance_request("Проверь портфель на соответствие профилю")
    assert is_profile_compliance_request("Соответствует ли мой портфель профилю?")
    assert not is_profile_compliance_request("Поставь минимальный рейтинг А в профиле")


def test_signal_risk_question_is_answered_from_registry_and_news():
    from bond_agent.issuer_risk import is_issuer_risk_request, issuer_from, issuer_risk_answer

    card = "Разбери риск по ЭнергоТехСервис 001P-09: что произошло, что с рейтингом и новостями эмитента"
    title = 'Расскажи подробнее: ООО "ЭНЕРГОТЕХСЕРВИС" — риск снижения рейтинга'
    assert is_issuer_risk_request(card) and issuer_from(card) == "ЭнергоТехСервис"
    assert is_issuer_risk_request(title) and issuer_from(title) == "ЭНЕРГОТЕХСЕРВИС"
    assert not is_issuer_risk_request("Какой риск у портфеля?")

    class Knowledge:
        async def call(self, name, args):
            assert name == "lookup_credit_ratings" and args == {"query": "ЭнергоТехСервис"}
            return json.dumps({"matches": [{"object_name": "ЭнергоТехСервис", "rating": "ruBBB", "agency": "Эксперт РА",
                                            "date": "01.10.2026", "isin": ""}]})

    feed = NewsFeed(articles=[_article("Эмитент: Атомный энергопромышленный комплекс")], sources=[{"available": True}])
    answer = asyncio.run(issuer_risk_answer("ЭнергоТехСервис", knowledge=Knowledge(), feed=feed))
    assert "ruBBB" in answer and "Эксперт РА" in answer
    assert "публикаций нет" in answer and "Пульс" not in answer
