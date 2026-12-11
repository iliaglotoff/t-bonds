

def test_profile_check_counts_issues_and_horizon():
    """Ручной тест 3 декабря 2026: сверка с профилем не замечала 5 выпусков при минимуме 10 и бумагу до 2041 года."""
    from datetime import date
    from types import SimpleNamespace

    from bond_agent.portfolio_analytics import BondFacts, horizon_end, profile_structure

    def bond(name, maturity, offer=None, call=False):
        return BondFacts(name=name, instrument_id=f"{name}_TQCB", quantity=1, nominal=1000, price_pct=100, aci=0,
                         ytm_pct=None, maturity=maturity, floating=False, offer=offer, issuer_call=call)

    today = date(2026, 12, 3)
    declaration = SimpleNamespace(min_issues=10, horizon_months=12)
    facts = [bond("ОФЗ 26232", date(2027, 10, 6)), bond("ОФЗ 26238", date(2041, 5, 15)),
             bond("Пут", date(2030, 1, 1), offer=(date(2027, 6, 1), "оферта")),
             bond("Колл", date(2030, 1, 1), offer=(date(2027, 6, 1), "колл"), call=True)]
    text = profile_structure(facts, declaration, today)
    assert "Выпусков 4, в профиле — от 10: не хватает 6." in text
    assert "до 03.12.2027" in text and "ОФЗ 26238 (15.05.2041)" in text and "Колл (01.01.2030)" in text
    assert "Пут" not in text and "ОФЗ 26232" not in text
    assert "соответствует" in profile_structure(facts[:1], SimpleNamespace(min_issues=1, horizon_months=12), today)
    assert horizon_end(date(2027, 1, 31), 1) == date(2027, 2, 28)


def test_purchase_beyond_profile_horizon_is_warned_not_blocked():
    """Ручной тест 3 декабря 2026: ОФЗ 26238 (2041) покупалась при горизонте 12 мес. без предупреждения."""
    from types import SimpleNamespace

    from bond_agent.agent import horizon_warning

    basket = SimpleNamespace(legs=[SimpleNamespace(name="ОФЗ 26238", maturity="2041-05-15"),
                                   SimpleNamespace(name="ОФЗ 26232", maturity="2027-10-06")])
    text = "Готово к покупке: 2 выпуска на 10 000 ₽. Нажмите «Подтвердить покупку»."
    warned = horizon_warning(text, basket, SimpleNamespace(horizon_months=12, confirmed=True))
    assert "ОФЗ 26238 — 15.05.2041" in warned and "ОФЗ 26232" not in warned.split("Погашение")[1]
    assert warned.endswith("Нажмите «Подтвердить покупку».")
    assert horizon_warning(text, basket, SimpleNamespace(horizon_months=12, confirmed=False)) == text
    assert horizon_warning(text, basket, SimpleNamespace(horizon_months=360, confirmed=True)) == text
