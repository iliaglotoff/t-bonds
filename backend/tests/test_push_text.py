"""Текст пуша о событии: что случилось с бумагой клиента и что ему сделать. Без сумм в рублях и номера счёта."""
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from bond_agent import push_text
from bond_agent.alerts import AlertStore
from bond_agent.monitor import Account, Holding, cash_finding, gov_finding
from bond_agent.monitor_store import EventInstrument, Finding, fact
from bond_agent.news_radar import news_findings


def stored(finding: Finding) -> str:
    """Событие в том виде, в каком его хранит сервер и читает отправка пуша."""
    return AlertStore._payload("event-one", finding, 1_800_000_000.0)


def push(finding: Finding) -> tuple[str, str]:
    return push_text.alert(finding.kind, stored(finding))


def paper(name: str = "Селигдар 001Р-06") -> list[EventInstrument]:
    return [EventInstrument(name=name)]


def test_weekly_signal_says_what_changed_in_plain_words_and_points_at_the_clients_paper():
    finding = Finding("issuer_weekly_risk", "production:7700000000:2026-11-27", "Селигдар — риск снижения рейтинга",
                      "На 2026-11-27 спред выпуска RU000A10D3S6 к ОФЗ — 640 б.п.", paper(), facts=[
                          fact("Спред к ОФЗ", "640 б.п."), fact("Дата наблюдения", "27.11.2026"),
                          fact("Основание", "высокий спред к ОФЗ"), fact("Горизонт риска", "30–60 дней")])
    title, body = push(finding)
    assert title == "Селигдар"
    assert body == ("Появился риск снижения рейтинга в ближайшие 30–60 дней. Доходность облигаций на 6,4 п.п. выше ОФЗ. "
                    "Проверьте свою бумагу Селигдар 001Р-06.")
    assert "б.п." not in body and "спред" not in body.lower() and "RU000A10D3S6" not in body


def test_weekly_signal_with_several_papers_or_a_large_spread():
    several = Finding("issuer_weekly_risk", "s", "Селигдар — риск снижения рейтинга", "",
                      paper() + paper("Селигдар 001Р-07"), facts=[fact("Спред к ОФЗ", "1 250 б.п.")])
    assert push(several)[1] == ("Появился риск снижения рейтинга. Доходность облигаций на 12,5 п.п. выше ОФЗ. "
                                "Проверьте свои бумаги этой компании.")
    bare = Finding("issuer_weekly_risk", "s", "Селигдар — риск снижения рейтинга", "")
    assert push(bare)[1] == "Появился риск снижения рейтинга. Откройте, чтобы увидеть основания."


def test_credit_radar_shows_how_the_yield_moved():
    finding = Finding("credit_radar", "Селигдар", "Селигдар — рынок видит больший риск", "За 4 недели доходность выросла.",
                      paper(), facts=[fact("Доходность за 4 недели", "18,2% → 21,4%"),
                                      fact("Цена, % номинала", "98,10% → 94,35%"), fact("Спред к рынку", "+2,1 п.п.")])
    assert push(finding) == ("Селигдар", "За 4 недели доходность облигаций выросла с 18,2% до 21,4%. "
                                         "Рынок стал считать компанию более рискованной. "
                                         "Проверьте свою бумагу Селигдар 001Р-06.")
    bare = Finding("credit_radar", "Селигдар", "Селигдар — рынок видит больший риск", "", paper())
    assert push(bare)[1] == "Рынок стал считать компанию более рискованной. Проверьте свою бумагу Селигдар 001Р-06."


def test_news_push_names_the_held_paper_and_carries_the_headline():
    stamp = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    data = {"entries": [{"tickers": ["RU000A10D3S6"], "article": {
        "id": "article-one", "title": "Селигдар отчитался о росте выручки", "published_at": stamp.isoformat(),
        "source": "Интерфакс", "url": "https://www.interfax.ru/business/1"}}]}
    holding = Holding(uid="bond-one", instrument_id="RU000A10D3S6_TQCB", name="Селигдар 001Р-06", quantity=1,
                      unit=Decimal(1000))
    finding, = news_findings(data, [holding], stamp)
    title, body = push(finding)
    assert title == "Селигдар 001Р-06"
    assert body == "Селигдар отчитался о росте выручки. Источник Интерфакс. Откройте новость в приложении."
    assert "interfax.ru" not in title + body and "RU000A10D3S6" not in title + body

    data["market"] = {"RU000A10D3S6": {"session": "2026-11-30", "spread": 640, "d5": 45}}
    data["entries"][0]["article"]["title"] = "«Интерфакс» узнал о планах Селигдара"
    reacted, = news_findings(data, [holding], stamp)
    assert push(reacted)[1] == "«Интерфакс» узнал о планах Селигдара. Откройте новость и посмотрите реакцию рынка."


def test_long_headline_keeps_the_call_to_open_the_news():
    finding = Finding("issuer_news", "article", "Очень длинный заголовок новости " * 8 + "\nвторая строка", "Источник",
                      instruments=paper(), source_title="Интерфакс")
    title, body = push(finding)
    assert title == "Селигдар 001Р-06"
    assert len(body) <= push_text.BODY_LIMIT and "\n" not in body
    assert body.startswith("Очень длинный заголовок новости") and body.endswith("… Откройте новость в приложении.")

    orphan = Finding("issuer_news", "article", "Короткая новость", "Источник", source_title="Интерфакс")
    assert push(orphan) == ("Интерфакс", "Короткая новость. Откройте новость в приложении.")


@pytest.mark.parametrize("finding, expected", [
    (Finding("rating", "bond-one", "ВИС ФИНАНС БО-П13 — рейтинг BB+", "Кредитный рейтинг — BB+.",
             facts=[fact("Рейтинг", "BB+"), fact("Агентство", "АКРА"), fact("Минимум в профиле", "BBB-")]),
     ("ВИС ФИНАНС БО-П13", "Рейтинг BB+ ниже минимума BBB- из вашего профиля. Решите, держать бумагу или продать.")),
    (Finding("rating", "bond-one", "ВИС ФИНАНС БО-П13 — рейтинг BB+", "Кредитный рейтинг — BB+."),
     ("ВИС ФИНАНС БО-П13", "Рейтинг BB+ ниже минимума из вашего профиля. Решите, держать бумагу или продать.")),
    (Finding("yield", "bond-one", "ОДК 001Р-03 — доходность 14,2%", "Доходность к погашению — 14,2%: ниже, чем у ОФЗ."),
     ("ОДК 001Р-03", "Доходность 14,2% ниже, чем у ОФЗ с тем же сроком. Посмотрите, стоит ли держать бумагу.")),
    (Finding("offer", "bond-one:2027-03-12", "ПГК 003Р-01 — оферта 12.03.2027",
             "12.03.2027 вы можете предъявить 3 шт. к выкупу по номиналу."),
     ("ПГК 003Р-01", "Оферта 12 марта. Бумагу можно сдать по номиналу, после оферты купон могут изменить. "
                     "Решите заранее, сдавать ли.")),
    (Finding("offer", "bond-one:2027-03-12", "ПГК 003Р-01 — оферта 12.03.2027",
             "12.03.2027 эмитент вправе досрочно погасить выпуск: 3 шт. вернутся на счёт деньгами по номиналу."),
     ("ПГК 003Р-01", "12 марта компания вправе досрочно погасить выпуск. Деньги вернутся на счёт. "
                     "Подумайте, куда их вложить.")),
    (Finding("maturity", "bond-one", "ПГК 003Р-01 — погашение 05.01.2027",
             "05.01.2027 выпуск погашается: за 3 шт. на счёт придёт 3 000 ₽ по номиналу."),
     ("ПГК 003Р-01", "Погашение 5 января. Деньги придут на счёт. Подумайте заранее, куда их вложить.")),
    (Finding("issuer_limit", "селигдар", "Селигдар — 23,5% счёта", "Доля компании выше лимита 20% из вашего профиля.",
             facts=[fact("Доля компании", "23,5%"), fact("Лимит в профиле", "20%")]),
     ("Селигдар", "Компания занимает 23,5% счёта при лимите 20% в вашем профиле. Посмотрите, сколько стоит продать.")),
    (Finding("issuer_limit", "селигдар", "Селигдар — 23,5% счёта", "Доля компании выше порога уведомления 20%.",
             facts=[fact("Доля компании", "23,5%"), fact("Порог уведомления", "20%")]),
     ("Селигдар", "Компания занимает 23,5% счёта, это выше порога 20%. Проверьте, не слишком ли много.")),
])
def test_sandbox_checks_name_the_paper_the_reason_and_the_decision(finding, expected):
    assert push(finding) == expected


def test_money_events_keep_rouble_amounts_off_the_lock_screen():
    account = Account(account_id="account-one", cash=Decimal(12_300), holdings=[
        Holding(uid="bond-one", instrument_id="ISIN_TQCB", name="Тестовый выпуск", quantity=10, unit=Decimal(1000))])
    cash = cash_finding(account, Decimal(12_300), [])
    assert "₽" in cash.title
    assert push(cash) == ("Деньги лежат без дохода", "На счёте накопились свободные деньги, их хватает на облигации. "
                                                     "Посмотрите, что подходит под ваш профиль.")

    gov = gov_finding(12.0, Decimal(4_000), 30.0, Decimal(0), [])
    title, body = push(gov)
    assert title == "Доля ОФЗ ниже профиля"
    assert body.startswith("Сейчас 12") and body.endswith("счёта, в вашем профиле не меньше 30%. Посмотрите, сколько докупить.")

    need = Finding("deadline", "item-one", "К 05.03.2027 нужно 50 000 ₽",
                   "Через 3 дн. срок вашего поручения. На счёте свободно 10 000 ₽ — не хватает 40 000 ₽.")
    assert push(need) == ("Срок поручения 5 марта", "К этой дате на счёте не хватает денег. Решите, какие бумаги продать.")
    enough = Finding("deadline", "item-one", "К 05.03.2027 нужно 50 000 ₽",
                     "Через 3 дн. срок вашего поручения. На счёте свободно 60 000 ₽ — этого хватает.")
    assert push(enough) == ("Срок поручения 5 марта", "К этой дате денег на счёте хватает.")
    reminder = Finding("deadline", "item-two", "Напоминание на 05.03.2027", "Через 3 дн.: проверить купоны.")
    assert push(reminder) == ("Напоминание на 5 марта", "Через 3 дн.: проверить купоны.")

    for finding in (cash, gov, need, enough):
        assert "₽" not in "".join(push(finding))


def test_stale_account_push_tells_what_to_do():
    finding = Finding("data_availability", "portfolio", "Счёт давно не обновлялся",
                      "T-Invest не вернул актуальные данные по счёту. Проверьте подключение позже.")
    assert push(finding) == ("Счёт давно не обновлялся", "Брокер не отдал свежие данные по счёту. "
                                                         "Откройте приложение и проверьте подключение.")


def test_trade_proposal_and_test_pushes_keep_their_fixed_text():
    assert push_text.alert("trade_proposal", stored(Finding("trade_proposal", "production:event", "Секрет", "5 000 ₽"))) == (
        "Нужно ваше решение", "Агент подготовил сделки. Откройте, чтобы посмотреть и подтвердить.")
    assert push_text.alert("monitor_test", None) == ("Тестовое уведомление T-Bonds", "Откройте ленту событий.")


def test_unreadable_or_unknown_events_fall_back_to_safe_text():
    assert push_text.alert("rating", None) == ("Новое событие T-Bonds", "Откройте ленту событий.")
    assert push_text.alert("rating", "[]") == ("Новое событие T-Bonds", "Откройте ленту событий.")
    unknown = Finding("future_kind", "x", "Новая проверка по счёту", "Текст с суммой 1 000 ₽ и номером счёта.")
    assert push(unknown) == ("Новая проверка по счёту", "Откройте, чтобы посмотреть подробности.")
    named = Finding("future_kind", "x", "Селигдар — новое обстоятельство", "Текст с суммой 1 000 ₽.")
    assert push(named) == ("Селигдар", "Новое обстоятельство. Откройте, чтобы посмотреть подробности.")
    priced = Finding("future_kind", "x", "Нужно 1 000 ₽", "Текст.")
    assert push(priced) == ("Новое событие T-Bonds", "Откройте ленту событий.")


def test_every_body_fits_the_lock_screen():
    long_name = "Государственная транспортная лизинговая компания 002Р-04"
    findings = [
        Finding("issuer_weekly_risk", "s", "ГТЛК — риск снижения рейтинга", "", paper(long_name),
                facts=[fact("Спред к ОФЗ", "640 б.п."), fact("Горизонт риска", "30–60 дней")]),
        Finding("credit_radar", "s", "ГТЛК — рынок видит больший риск", "", paper(long_name),
                facts=[fact("Доходность за 4 недели", "18,2% → 21,4%")]),
    ]
    for finding in findings:
        title, body = push(finding)
        assert title == "ГТЛК" and len(body) <= push_text.BODY_LIMIT
        # Цифра уступает место действию: клиент всё равно видит, какую бумагу проверить.
        assert body.endswith(f"Проверьте свою бумагу {long_name}.")
