from datetime import date

import pytest

from bond_agent.declaration import DeclarationStore
from bond_agent.instructions import parse_instruction, reply_text
from bond_agent.monitor import Account, check_deadlines
from test_mobile_api import client  # noqa: F401 — общая изолированная база и вход

TODAY = date(2026, 11, 17)


@pytest.mark.parametrize("text, kind, raw, wording", [
    ("Купоны реинвестируй", "coupons", "reinvest", "Купоны реинвестировать"),
    ("купоны оставляй на счёте", "coupons", "cash", "Купоны оставлять на счёте"),
    ("Не покупай застройщиков", "sector", "девелопмент", "Не покупать отрасль: девелопмент"),
    ("не бери банки", "sector", "банки", "Не покупать отрасль: банки"),
    ("Держи треть портфеля в ОФЗ", "gov_share", "33", "Держать долю ОФЗ не меньше 33%"),
    ("пусть в ОФЗ будет не меньше 20%", "gov_share", "20", "Держать долю ОФЗ не меньше 20%"),
    ("На одну компанию не больше 5%", "issuer_limit", "5", "На одну компанию не больше 5%"),
])
def test_plain_orders_are_understood_without_a_prefix(text, kind, raw, wording):
    draft = parse_instruction(text, TODAY)
    assert draft is not None and (draft.kind, draft.raw, draft.text) == (kind, raw, wording)
    assert "Изменит профиль" in draft.effect


def test_deadline_takes_the_next_date_and_the_amount():
    draft = parse_instruction("К марту понадобится 200 000 ₽", TODAY)
    assert draft.kind == "deadline" and draft.due_date == "2027-03-01" and draft.amount_rub == 200_000
    assert draft.text == "К 01.03.2027 нужно 200 000 ₽"

    same_year = parse_instruction("к 25 декабря мне нужно 1,5 млн", TODAY)
    assert same_year.due_date == "2026-12-25" and same_year.amount_rub == 1_500_000


@pytest.mark.parametrize("text", [
    "Купи ОФЗ на 20% денег",                 # покупка, а не поручение
    "Сколько купонов придёт в декабре?",      # вопрос
    "Что будет, если не покупать застройщиков?",
    "Какая доля ОФЗ у меня сейчас",
    "Подбери облигации на 3 года",
    "Привет",
])
def test_questions_and_purchases_are_not_instructions(text):
    assert parse_instruction(text, TODAY) is None


def test_explicit_prefix_saves_free_text_and_still_recognises_parameters():
    free = parse_instruction("Поручение: предупреждай, если рейтинг любой бумаги снизят", TODAY)
    assert free.kind == "text" and free.text == "Предупреждай, если рейтинг любой бумаги снизят"
    assert parse_instruction("Запомни: держи половину в ОФЗ", TODAY).raw == "50"
    assert parse_instruction("Поручение:", TODAY) is None


def test_reply_says_what_was_understood_and_that_nothing_is_saved_yet():
    draft = parse_instruction("Держи треть портфеля в ОФЗ", TODAY)
    draft.now = "Сейчас ОФЗ — 9,8% счёта."
    text = reply_text(draft)
    assert text.startswith("Понял поручение: держать долю ОФЗ не меньше 33%.")
    assert "9,8%" in text and "«Сохранить»" in text


def test_saved_instruction_changes_the_profile_and_cancelling_restores_it(tmp_path):
    store = DeclarationStore(tmp_path / "declaration.json")
    store.save_draft({"profile_type": "rational", "coupon_policy": "cash", "excluded_sectors": ["банки"]})
    store.confirm()

    d = store.add_instruction("Купоны реинвестировать", kind="coupons", value="reinvest")
    d = store.add_instruction("Не покупать отрасль: девелопмент", kind="sector", value="девелопмент")
    d = store.add_instruction("Держать долю ОФЗ не меньше 33%", kind="gov_share", value="33")
    assert (d.coupon_policy, d.excluded_sectors, d.min_gov_share_pct) == ("reinvest", ["банки", "девелопмент"], 33)
    assert d.confirmed is True  # поручение дал сам клиент — профиль остаётся подтверждённым
    assert [i.effect for i in d.instructions] == ["Изменило профиль: купоны", "Изменило профиль: отрасли", "Изменило профиль: доля ОФЗ"]

    for item in list(d.instructions):
        d = store.remove_instruction(item.id)
    assert (d.coupon_policy, d.excluded_sectors, d.min_gov_share_pct, d.instructions) == ("cash", ["банки"], 0, [])


def test_bad_instruction_values_are_rejected(tmp_path):
    store = DeclarationStore(tmp_path / "declaration.json")
    with pytest.raises(ValueError):
        store.add_instruction("Купоны", kind="coupons", value="burn")
    with pytest.raises(ValueError):
        store.add_instruction("Доля", kind="gov_share", value="140")
    with pytest.raises(ValueError):
        store.add_instruction("Срок", kind="deadline", due_date=date(2020, 1, 1), amount_rub=1000)
    assert store.get() is None  # отклонённое поручение ничего не записало


def test_deadline_reminder_appears_two_weeks_ahead_and_names_the_shortage(tmp_path):
    from datetime import timedelta
    from decimal import Decimal

    store = DeclarationStore(tmp_path / "declaration.json")
    due = date.today() + timedelta(days=30)
    d = store.add_instruction("К сроку нужно 200 000 ₽", kind="deadline", due_date=due, amount_rub=200_000)
    account = Account(account_id="a", cash=Decimal("4489"))

    assert check_deadlines(account, d, due - timedelta(days=20)) == []          # рано
    found = check_deadlines(account, d, due - timedelta(days=10))
    assert len(found) == 1 and found[0].kind == "deadline" and found[0].subject == d.instructions[0].id
    assert "200 000 ₽" in found[0].title and "не хватает 195 511 ₽" in found[0].text and not found[0].actions
    rich = Account(account_id="a", cash=Decimal("250000"))
    assert "этого хватает" in check_deadlines(rich, d, due - timedelta(days=1))[0].text
    assert check_deadlines(account, d, due + timedelta(days=1)) == []           # срок прошёл


def test_chat_shows_an_instruction_card_and_only_the_button_saves_it(client):
    from test_mobile_api import _login

    h = _login(client)
    reply = client.post("/v1/chat", json={"messages": [{"role": "user", "content": "Не покупай застройщиков"}]}, headers=h)
    assert reply.status_code == 200, reply.text
    data = reply.json()
    card = data["instruction"]
    assert (card["kind"], card["raw"], card["title"]) == ("sector", "девелопмент", "Не покупать")
    assert data["reply"].startswith("Понял поручение") and data.get("basket") is None and data.get("order") is None
    assert client.get("/v1/declaration", headers=h).json()["declaration"] is None  # чат сам ничего не сохранил

    saved = client.post("/v1/profile/instructions", headers=h,
                        json={"text": card["text"], "kind": card["kind"], "value": card["raw"]})
    assert saved.status_code == 200, saved.text
    declaration = saved.json()["declaration"]
    assert declaration["excluded_sectors"] == ["девелопмент"]
    assert declaration["instructions"][0]["effect"] == "Изменило профиль: отрасли"

    assert client.post("/v1/profile/instructions", headers=h,
                       json={"text": "Доля", "kind": "gov_share", "value": "140"}).status_code == 422
    # обычный вопрос карточку поручения не получает
    usual = client.post("/v1/chat", json={"messages": [{"role": "user", "content": "отмени"}]}, headers=h).json()
    assert usual.get("instruction") is None


def test_instruction_card_stays_in_chat_history(client):
    from test_mobile_api import _login

    h = _login(client)
    client.post("/v1/chat", json={"messages": [{"role": "user", "content": "Купоны реинвестируй"}]}, headers=h)
    messages = client.get("/v1/chat/history", headers=h).json()["messages"]
    assert messages[-1]["instruction"]["kind"] == "coupons" and messages[-2].get("instruction") is None
