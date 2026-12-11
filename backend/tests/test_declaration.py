from pathlib import Path

import pytest
from pydantic import ValidationError

from bond_agent.declaration import DeclarationStore


def test_saves_unconfirmed_draft(tmp_path: Path) -> None:
    store = DeclarationStore(tmp_path / "declaration.json")
    declaration = store.save_draft(
        {
            "horizon_months": 36,
            "amount_rub": 500_000,
            "max_drawdown_pct": 5,
            "min_rating": "A-",
            "excluded_sectors": ["девелопмент"],
            "max_issuer_share_pct": 10,
            "min_issues": 10,
            "liquidity_limit_pct_of_daily_turnover": 10,
            "coupon_policy": "reinvest",
            "switch_threshold_rub": 1000,
            "qualified_investor": False,
            "confirmed": True,
        }
    )
    assert declaration.confirmed is False
    assert store.get() == declaration


def test_rejects_impossible_drawdown(tmp_path: Path) -> None:
    store = DeclarationStore(tmp_path / "declaration.json")
    with pytest.raises(ValidationError):
        store.save_draft({"max_drawdown_pct": 101})


def test_confirm_marks_rules_and_any_new_save_makes_them_a_draft_again(tmp_path):
    store = DeclarationStore(tmp_path / "declaration.json")
    assert store.confirm() is None  # подтверждать нечего

    store.save_draft({"horizon_months": 24, "amount_rub": 300_000})
    confirmed = store.confirm()
    assert confirmed is not None and confirmed.confirmed is True
    assert store.get().confirmed is True and store.get().horizon_months == 24

    assert store.save_draft({"horizon_months": 12, "amount_rub": 300_000}).confirmed is False


def test_profile_keeps_type_answers_and_instructions_when_one_field_changes(tmp_path):
    from bond_agent.declaration import CLIENT_ONLY_FIELDS

    store = DeclarationStore(tmp_path / "declaration.json")
    store.save_draft({"profile_type": "rational", "risk_level": 3, "min_rating": "A+",
                      "answers": {"goal": "income", "experience": ["bonds"]}})
    store.add_instruction("Купоны реинвестируй")
    store.confirm()

    # Модель в чате меняет один параметр: тип профиля, анкета и поручения остаются, чужие поля не принимаются.
    changed = store.merge_draft({"min_rating": "AA-", "profile_type": "professional", "instructions": []},
                                protect=CLIENT_ONLY_FIELDS)
    assert changed.min_rating == "AA-" and changed.profile_type == "rational"
    assert changed.answers["goal"] == "income" and [i.text for i in changed.instructions] == ["Купоны реинвестируй"]
    assert changed.confirmed is False  # изменённый профиль клиент подтверждает заново


def test_instructions_are_added_removed_and_reach_the_model_context(tmp_path):
    from bond_agent.declaration import profile_text

    store = DeclarationStore(tmp_path / "declaration.json")
    store.save_draft({"profile_type": "moderate_conservative", "min_rating": "AA-", "max_drawdown_pct": 5})
    store.confirm()
    d = store.add_instruction("  Держи треть портфеля в ОФЗ ")
    assert d.confirmed is True and d.instructions[0].text == "Держи треть портфеля в ОФЗ"

    text = profile_text(d)
    assert "Умеренно консервативный" in text and "от AA-" in text and "Держи треть портфеля в ОФЗ" in text
    assert "декларац" not in text.lower() and "{" not in text

    assert store.remove_instruction(d.instructions[0].id).instructions == []


def test_profile_type_outside_the_seven_is_rejected(tmp_path):
    store = DeclarationStore(tmp_path / "declaration.json")
    with pytest.raises(ValidationError):
        store.save_draft({"profile_type": "yolo"})
    with pytest.raises(ValidationError):
        store.save_draft({"risk_level": 8})
