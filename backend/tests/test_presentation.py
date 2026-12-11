import json

from bond_agent.presentation import compact_tool_preview, humanize_agent_response


def test_hides_internal_tool_names_and_api_fields() -> None:
    answer = (
        "Я получу данные через `invest_get_bond` по accountId и instrumentId, "
        "затем вызову lookup_credit_ratings."
    )

    result = humanize_agent_response(answer)

    assert "invest_get_bond" not in result
    assert "lookup_credit_ratings" not in result
    assert "accountId" not in result
    assert "instrumentId" not in result
    assert "T‑Invest" in result
    assert "рейтинг" in result


def test_hides_raw_bond_flags_and_trading_codes() -> None:
    answer = (
        "TQCB, плавающий (`floatingCouponFlag=true`), "
        "4 купона (`couponQuantityPerYear=4`), "
        "амортизация (`amortizationFlag=true`), НКД (ACI), ORDER_TYPE_LIMIT."
    )

    result = humanize_agent_response(answer)

    assert "floatingCouponFlag" not in result
    assert "couponQuantityPerYear" not in result
    assert "amortizationFlag" not in result
    assert "ORDER_TYPE_LIMIT" not in result
    assert "ACI" not in result
    assert "лимитная заявка" in result


def test_humanizes_market_and_qualification_details() -> None:
    answer = """(данные T‑Invest, режим TQCB — торги доступны через API)
- **Купон:** 4 раза в год (quarterly)
- **Торги:** MOEX Weekend Plus Bonds, доступна через T‑Invest
- **Требуемый тест:** «Структурные доходные облигации» (structured_income_bonds)
- **Плечо (dlongClient):** 0,35
"""

    result = humanize_agent_response(answer)

    assert "TQCB" not in result
    assert "API" not in result
    assert "quarterly" not in result
    assert "structured_income_bonds" not in result
    assert "dlongClient" not in result
    assert "доступны через T‑Invest" in result


def test_removes_code_formatting_around_internal_market_field() -> None:
    answer = (
        "Доходность показана ровно как `INSTRUMENT_VALUE_YIELD` T-Invest MCP; "
        "это не НКД."
    )

    result = humanize_agent_response(answer)

    assert "INSTRUMENT_VALUE_YIELD" not in result
    assert "MCP" not in result
    assert "`" not in result
    assert "показатель доходности T‑Invest" in result
    assert "T‑Invest T‑Invest" not in result


def test_compact_market_preview_is_readable_and_limited_to_50_chars() -> None:
    payload = {
        "content": [
            {
                "type": "text",
                "text": json.dumps(
                    {
                        "instruments": [
                            {
                                "ticker": "RU000A10DDT6",
                                "values": [
                                    {
                                        "type": "INSTRUMENT_VALUE_LAST_PRICE",
                                        "value": {"value": "101.25"},
                                    },
                                    {
                                        "type": "INSTRUMENT_VALUE_YIELD",
                                        "value": {"value": "17.4"},
                                    },
                                ],
                            }
                        ]
                    }
                ),
            }
        ]
    }

    lines = compact_tool_preview("invest_get_market_values", json.dumps(payload))

    assert lines
    assert "цена 101.25" in lines[0]
    assert "доходность 17.4" in lines[0]
    assert all(len(line) <= 50 for line in lines)


def test_compact_rating_preview_shows_business_values_not_json() -> None:
    result = json.dumps(
        {
            "matches": [
                {
                    "isin": "RU000A10DDT6",
                    "object_name": "Выпуск Сбербанк 001Р",
                    "subject_name": "ПАО Сбербанк",
                    "agency": "АКРА",
                    "rating": "AA-(RU)",
                    "date": "2026-11-01",
                }
            ]
        },
        ensure_ascii=False,
    )

    lines = compact_tool_preview("lookup_credit_ratings", result)

    assert lines == [
        "Объект: Выпуск Сбербанк 001Р",
        "Эмитент: ПАО Сбербанк",
        "Рейтинг: АКРА · AA-(RU)",
        "Дата: 2026-11-01",
    ]
    assert all("{" not in line for line in lines)


def test_compact_rating_preview_explains_why_nothing_was_found() -> None:
    result = json.dumps(
        {
            "query": "RU000A10F8G8",
            "matches": [],
            "checked_sources": [
                {"agency": "Банк России", "url": "https://example.test"}
            ],
            "errors": [],
        },
        ensure_ascii=False,
    )

    lines = compact_tool_preview("lookup_credit_ratings", result)

    assert lines[0] == "Объект: RU000A10F8G8"
    assert any("совпадений нет" in line for line in lines)
    assert any("Банк России" in line for line in lines)
    assert all(len(line) <= 50 for line in lines)
