"""Сводка отправленных заявок: склонения, числа по-русски и прежние сохранённые тексты."""
import pytest

from bond_agent.monitor_store import MonitorEvent
from bond_agent.rebalance_summary import money, portfolio_lines, readable, readable_history, sent_line


@pytest.mark.parametrize("sells, buys, total, text", [
    (1, 0, 1, "Отправили 1 заявку на продажу."),
    (3, 0, 3, "Отправили 3 заявки на продажу."),
    (0, 11, 11, "Отправили 11 заявок на покупку."),
    (2, 1, 3, "Отправили 3 заявки, на продажу 2 и на покупку 1."),
    (2, 0, 5, "Отправили 2 из 5 заявок на продажу."),
    (0, 0, 2, "Заявки не отправлены."),
])
def test_sent_orders_are_declined(sells, buys, total, text):
    assert sent_line(sells, buys, total) == text


def test_numbers_use_comma_and_unknown_past_is_not_shown_as_zero():
    assert money(1234567.5) == "1 234 567,50 ₽"
    assert portfolio_lines(None, 10, 21, None, 9.74) == (
        "Свободные деньги 10,00 ₽. В портфеле 21 выпуск.\nДоля крупнейшей компании 9,74%.")


def test_saved_summary_is_shown_in_current_words():
    saved = ("Сводка продажи: отправлено 3 из 3 заявок.\nПродажа — 3 заявок; покупка — 0.\n\n"
             "Свободные деньги: 242.06 → 2 446.85 ₽. В портфеле сейчас 2 выпусков.\n"
             "Доля крупнейшей компании: 14.61% → 9.74%.\n"
             "Отправка заявки не гарантирует исполнения; состояние сделок — в разделе «Заявки».")
    expected = ("Отправили 3 заявки на продажу.\n\n"
                "Свободные деньги были 242,06 ₽, стали 2 446,85 ₽. В портфеле 2 выпуска.\n"
                "Доля крупнейшей компании была 14,61%, стала 9,74%.\n\n"
                "Отправка не гарантирует исполнения. Заявки и сделки — во вкладке «Операции».")
    event = MonitorEvent(kind="rebalance", title="План продажи облигаций", text=saved, status="confirmed",
                         account_id="a", subject="sale_all")
    assert event.public()["text"] == expected
    assert event.text == saved                         # сохранённое событие не переписывается
    assert readable(expected) == expected


def test_saved_summary_without_portfolio_and_other_texts():
    saved = ("Сводка ребалансировки: отправлено 1 из 2 заявок.\nПродажа — 1 заявок; покупка — 0."
             "\nОбновить портфель пока не удалось. Исполнение проверьте в разделе «Заявки».")
    assert readable(saved) == ("Отправили 1 из 2 заявок на продажу.\n\n"
                               "Обновить портфель пока не удалось. Исполнение проверьте во вкладке «Операции».")
    assert readable("Сводка ребалансировки: отправлена 1 заявка.") == "Сводка ребалансировки: отправлена 1 заявка."


def test_saved_plan_numbers_get_a_comma_and_dates_stay():
    assert readable("Свободно до сделок: 12 345.67 ₽, доля 14.6%. Погашение 30.11.2033.") == (
        "Свободно до сделок: 12 345,67 ₽, доля 14,6%. Погашение 30.11.2033.")


def test_chat_history_cards_are_reworded_without_touching_the_saved_state():
    saved = ("Сводка продажи: отправлено 1 из 1 заявок.\nПродажа — 1 заявок; покупка — 0."
             "\nОбновить портфель пока не удалось. Исполнение проверьте в разделе «Заявки».")
    state = {"messages": [{"id": "1", "me": True, "text": "Продай всё за 10.5 %"},
                          {"id": "2", "me": False, "text": "ок", "rebalance": {"account_id": "a", "event": {"id": "e", "text": saved}}}],
             "context": [{"role": "assistant", "content": saved}]}
    shown = readable_history(state)
    assert shown["messages"][1]["rebalance"]["event"]["text"].startswith("Отправили 1 заявку на продажу.")
    assert shown["messages"][0] == state["messages"][0] and shown["context"] == state["context"]   # слова клиента не трогаем
    assert state["messages"][1]["rebalance"]["event"]["text"] == saved
    assert readable_history({"messages": [], "context": []}) == {"messages": [], "context": []}
