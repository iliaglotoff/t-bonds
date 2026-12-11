from scripts.run_fixed_scenarios import scenario_problem


def test_successful_http_does_not_hide_wrong_account_routing():
    assert scenario_problem("Покажи доли эмитентов.", {"reply":"Подобрал 5 выпусков"})
    assert scenario_problem("Покажи ближайшие купоны.", {"reply":"Подобрал 5 выпусков"})
    assert not scenario_problem("Покажи ближайшие купоны.", {"reply":"Облигаций на счёте нет."})


def test_selection_count_and_invented_issue_are_reported():
    prompt = "Подбери три рублёвые облигации на три года."
    assert scenario_problem(prompt, {"table":{"rows":[[0]]*5}})
    assert not scenario_problem(prompt, {"table":{"rows":[[0]]*3}})
    prompt = "Подготовь лимитную покупку одного лота ОФЗ."
    assert scenario_problem(prompt, {"reply":"Не удалось найти ОФЗ 26242."})
    assert not scenario_problem(prompt, {"reply":"Какой выпуск ОФЗ купить?"})


def test_quote_errors_are_not_zero_balances():
    import pytest
    from bond_agent.portfolio_builder import required_mcp_list

    assert required_mcp_list('{"structuredContent":{"money":[]}}', "money") == []
    with pytest.raises(ValueError):
        required_mcp_list('{"structuredContent":{}}', "money")
    with pytest.raises(RuntimeError):
        required_mcp_list('{"isError":true}', "money")


def test_csv_success_requires_the_downloadable_attachment():
    prompt = "Сделай CSV по найденным облигациям."
    assert scenario_problem(prompt, {"reply": "[Скачать CSV](sandbox:/result.csv)"})
    assert not scenario_problem(prompt, {"table": {"csv": "Выпуск\nОФЗ"}})
