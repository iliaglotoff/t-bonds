"""Explain an existing selection without fetching it again or preparing a trade."""
from __future__ import annotations

import re

from .basket import Basket, BasketStore
from .config import Settings
from .table_artifacts import TableArtifact


def is_selection_explanation(text: str) -> bool:
    query = " ".join(text.lower().replace("ё", "е").split())
    question = re.search(r"почему|зачем|объясни\w*|поясни\w*|обосну\w*|по каким критери", query)
    selection = re.search(r"выбр\w*|выбор\w*|подбор\w*|подобра\w*|(?:эти|этих|именно эти)\s+(?:бумаг\w*|облигац\w*|выпуск\w*)", query)
    # A new selection/order takes precedence over an explanation in the same message.
    action = re.search(r"\b(?:купи|докупи|продай|отмени|подбери|собери|замени|ребалансируй)\b", query)
    return bool(question and selection and not action)


def selected_basket(settings: Settings) -> Basket | None:
    basket = BasketStore(settings.basket_path).get()
    environment = "sandbox" if settings.is_sandbox else "production"
    if (basket is None or not basket.legs or not settings.sandbox_account_id
            or basket.account_id != settings.sandbox_account_id or basket.environment != environment):
        return None
    return basket


def selection_facts(basket: Basket) -> dict:
    """Only archived facts; current profile/holdings cannot explain a past decision."""
    return {
        "selection": basket.title,
        "as_of": basket.created_at.isoformat(),
        "status": basket.status,
        "budget_rub": basket.budget_rub,
        "total_rub": basket.total_rub,
        "warnings": basket.warnings,
        "bonds": [leg.model_dump(include={"name", "isin", "rating", "rating_date", "yield_pct", "maturity",
                                          "call_date", "quantity", "amount_rub"}) for leg in basket.legs],
    }


def selection_summary(basket: Basket) -> str:
    """Provider-independent factual explanation, never an invented selection rationale."""
    lines = [f"В последней подборке использовался критерий: {basket.title}.",
             "По сохранённому расчёту:"]
    for leg in basket.legs:
        facts = []
        if leg.rating:
            facts.append(f"рейтинг {leg.rating}" + (f" на {leg.rating_date}" if leg.rating_date else ""))
        if leg.yield_pct is not None:
            facts.append(f"доходность {leg.yield_pct:g}%")
        if leg.maturity:
            facts.append(f"погашение {leg.maturity[:10]}")
        if leg.call_date:
            facts.append(f"оферта {leg.call_date[:10]}")
        facts.append(f"{leg.quantity} шт. на {leg.amount_rub:,.2f} ₽".replace(",", " "))
        lines.append(f"• {leg.name}: " + "; ".join(facts) + ".")
    lines.extend(basket.warnings)
    lines.append("Это данные на момент подбора, а не текущие котировки. Доходность не гарантирована; "
                 "подробные причины ранжирования в этом расчёте не сохранены, поэтому я их не придумываю.")
    return "\n\n".join(lines)


def research_selection_summary(table: TableArtifact) -> str:
    lines = [f"Условия подбора — {table.notes}." if table.notes
             else "В сохранённой подборке можно сравнить рейтинг, срок и доходность выпусков."]
    for row in table.rows[:3]:
        item = dict(zip(table.columns, row))
        grade = str(item.get("Рейтинг") or "—").split(" · ")[-1]
        maturity = item.get("Погашение")
        facts = []
        if grade != "—":
            facts.append(f"рейтинг {grade}")
        if maturity and maturity != "—":
            facts.append(f"погашение {maturity}")
        yield_pct = item.get("Доходность T‑Invest, %")
        if yield_pct and yield_pct != "—":
            facts.append(f"доходность {str(yield_pct).replace('.', ',')}%")
        if facts and item.get("Выпуск"):
            lines.append(f"- {item['Выпуск']} — {', '.join(facts)}.")
    return "\n".join(lines)


def selection_table_reply(text: str, table: TableArtifact | None) -> tuple[str, bool] | None:
    """Reuse the published discovery table when the user refers back to a selection."""
    query = " ".join(text.casefold().replace("ё", "е").split()).rstrip(".!?")
    export = re.fullmatch(r"(?:сделай|покажи|выгрузи|скачай|дай|пришли) (?:в )?csv (?:по |для |с )?(?:найденн|подобранн|эт)[а-я]* (?:облигац|бумаг|выпуск)[а-я]*", query)
    compare = re.search(
        r"(?:^|[.!?]\s+)(?:коротко )?сравни (?:(?:их|эти выпуски по) )?"
        r"доходност[ьи] и (?:подтвержденные )?рейтинги$", query,
    )
    sources = re.match(r"покажи источники рейтингов и даты(?:$|[,!.?])", query)
    if (re.search(r"\bриск\w*\b", query) and re.search(
            r"(?:такого|такой|этого|предложенного) портфел|(?:этой|такой|предложенной) подборк|"
            r"(?:этих|предложенных|подобранных) (?:облигац|бумаг|выпуск)", query)
            and table and table.title == "Подобранные облигации"):
        from .bond_research import RATING_ORDER, _rating_grade

        lines = ["**Риски предложенной подборки**"]
        if "Рейтинг" in table.columns and "Выпуск" in table.columns:
            col, name = table.columns.index("Рейтинг"), table.columns.index("Выпуск")
            grades = [(grade, str(row[name])) for row in table.rows if len(row) > max(col, name)
                      and (grade := _rating_grade(str(row[col] or "").split(" · ")[-1])) in RATING_ORDER]
            if grades:
                grade, issue = min(grades, key=lambda x: RATING_ORDER[x[0]])
                lines.append(f"- Минимальный известный рейтинг в подборке — {grade} у выпуска {issue}.")
            if len(grades) < len(table.rows):
                lines.append("- По части выпусков в подборке нет подтверждённого рейтинга.")
        lines.extend(["- При росте ставок цена бумаг может снизиться. При продаже до погашения возможен убыток.",
                      "- Общий риск зависит от суммы покупки каждого выпуска. В подборке указаны кандидаты без весов."])
        return "\n".join(lines), False
    if not (export or compare or sources):
        return None
    if table is None or table.title != "Подобранные облигации":
        return "Сначала подберите выпуски. По готовой подборке можно сравнить рейтинги и выгрузить CSV.", False
    if export:
        return "CSV с последней подборкой доступен под таблицей.", True
    if sources:
        return "Даты рейтингов и ссылки на опубликованные релизы приведены в таблице последней подборки.", True
    return "В таблице приведены доходности и подтверждённые рейтинги выпусков на момент подбора.", True
