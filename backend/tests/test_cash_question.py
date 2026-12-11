import pytest

from bond_agent.agent import is_cash_question


@pytest.mark.parametrize("text", [
    "Сколько свободных денег на счёте?",
    "Сколько у меня денег",
    "Какой остаток?",
    "Покажи баланс",
])
def test_cash_question_gets_the_balance_answer(text):
    assert is_cash_question(text)


@pytest.mark.parametrize("text", [
    # Текст кнопки «Вложить по профилю»: раньше на неё приходил остаток и та же кнопка снова.
    "Собери портфель по моему профилю на свободные деньги",
    "Вложи свободные деньги",
    "Подбери облигации на свободные деньги",
    "Купи ОФЗ 26242 на все свободные деньги",
    "Сформируй портфель на остаток",
])
def test_request_to_use_free_cash_is_not_a_balance_question(text):
    assert not is_cash_question(text)
