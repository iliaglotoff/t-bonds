"""Yield rankings calculated from the full available catalogue, outside model planning."""
from __future__ import annotations

import json
import re
import uuid
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from .bond_research import _emit, _is_ofz, _market_rows, _mcp_data, _rating_score, discovery_filters, sane_yield
from .portfolio_builder import SECTOR_ISSUERS
from .concurrency import market_batches, bounded_map


def _number(value: Any) -> Decimal | None:
    try:
        result = Decimal(str(value).replace(",", "."))
        return result if result.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def _identity(row: dict) -> tuple[str, str]:
    return str(row.get("ticker", "")), str(row.get("classCode", ""))


async def rank_bonds_by_yield(*, gateway, knowledge, local_tools, declaration, question: str, event_sink=None) -> str:
    query = question.lower()
    match = re.search(r"(?:топ|top)\s*[-–]?\s*(\d+)", query)
    count = min(20, max(1, int(match.group(1)))) if match else 10
    low = any(word in query for word in ("минимальн", "низк", "наименьш"))
    both = low and (len(re.findall(r"(?:топ|top)\s*\d+", query)) > 1 or any(word in query for word in ("максимальн", "высок", "наибольш")))
    rules = declaration if any(word in query for word in ("по правилам", "моим правилам", "по профилю", "моему профилю", "деклараци")) and not any(word in query for word in ("без фильтр", "по всему рынку")) else None
    today = date.today()
    args = {"currency": "rub", "instrumentStatus": "INSTRUMENT_STATUS_BASE", "maturityDateFrom": today.isoformat(), "perpetualFlag": False, "responseView": ["FULL"]}
    end = today + timedelta(days=round(rules.horizon_months * 30.4375)) if rules else None
    asked_end = discovery_filters(question, today)["maturity_to"]
    if asked_end:
        end = min(end, asked_end) if end else asked_end
    if end:
        args["maturityDateTo"] = end.isoformat()
    eid = f"ranking-{uuid.uuid4().hex}"
    def status(tool, label, state, detail):
        _emit(event_sink, event_id=eid + tool, tool=tool, label=label, status=state, detail=detail)
    status("invest_list_bonds", "Каталог облигаций", "running", "Рублёвые выпуски")
    catalog = await gateway.full_bond_catalog(args)
    excluded = []
    if rules:
        for sector in rules.excluded_sectors:
            for label, words in SECTOR_ISSUERS.values():
                if sector.lower()[:5] in label.lower():
                    excluded.extend(words)
    kind = discovery_filters(question, today)["kind"]
    candidates = {}
    for row in catalog:
        key = _identity(row)
        try:
            maturity = date.fromisoformat(str(row.get("maturityDate", ""))[:10])
        except ValueError:
            continue
        if not all(key) or maturity <= today or (end and maturity > end) or row.get("perpetualFlag"):
            continue
        if not row.get("apiTradeAvailableFlag", True) or row.get("requiredTests"):
            continue
        if row.get("forQualInvestorFlag") and not (declaration and declaration.qualified_investor):
            continue
        if str((row.get("nominal") or {}).get("currency", "")).lower() != "rub":
            continue
        if any(word in str(row.get("name", "")).lower() for word in excluded):
            continue
        # Флоатеры (в том числе ОФЗ‑ПК 29xxx) не сравниваем по доходности: у них купон меняется вместе со ставкой.
        if row.get("floatingCouponFlag"):
            continue
        if (kind == "ofz" and not _is_ofz(row)) or (kind == "corporate" and _is_ofz(row)):
            continue
        candidates[key] = row
    status("invest_list_bonds", "Каталог облигаций", "done", f"Выпусков: {len(candidates)}")
    if not candidates:
        return "В выбранной области сравнения нет доступных рублёвых выпусков."
    status("invest_get_market_values", "Проверка доходности", "running", f"Выпусков: {len(candidates)}")
    keys = list(candidates)
    market = {}
    for result in await market_batches(gateway, ["_".join(key) for key in keys]):
        market.update(_market_rows(_mcp_data(result)))
    priced = []
    for key, row in candidates.items():
        values = market.get(key, {})
        price, yld = _number(values.get("price")), _number(values.get("yield"))
        if price is not None and price > 0 and yld is not None:
            priced.append({**row, "price": price, "yield": yld})
    priced.sort(key=lambda row: (row["yield"], _identity(row)))
    status("invest_get_market_values", "Проверка доходности", "done", f"С ценой и доходностью: {len(priced)}")
    if not priced:
        return "По доступным выпускам сейчас нет опубликованных цены и доходности. Списки не сформированы; повторите позже."
    ratings = {}
    async def qualifies(row):
        if not rules or str(row.get("name", "")).lower().startswith("офз"):
            return True
        key = _identity(row)
        if key not in ratings:
            status("lookup_credit_ratings", "Проверка рейтингов", "running", str(row.get("name", "")))
            payload = json.loads(await knowledge.call("lookup_credit_ratings", {"query": row.get("isin") or row.get("name")}))
            ratings[key] = next((r for r in payload.get("matches", []) if isinstance(r, dict)), {})
        return _rating_score(str(ratings[key].get("rating", ""))) >= _rating_score(rules.min_rating)
    async def selected(ordered):
        if not rules:
            return ordered[:count]
        result = []
        for start in range(0, len(ordered), 3):
            batch = ordered[start:start + 3]
            checks = await bounded_map(qualifies, batch)
            result.extend(row for row, accepted in zip(batch, checks) if accepted)
            if len(result) >= count:
                break
        return result[:count]
    groups = []
    if not low or both:
        groups.append(("Максимальная", await selected(list(reversed(priced)))))
    if low:
        groups.append(("Минимальная", await selected(priced)))
    rows = []
    for label, items in groups:
        for rank, row in enumerate(items, 1):
            rows.append([label, rank, row.get("name", ""), row.get("isin", ""), str(row["yield"]), str(row["price"]), str(row.get("maturityDate", ""))[:10]])
    if not rows:
        return "Среди выпусков с опубликованной доходностью нет бумаг с подтверждённым минимальным рейтингом из ваших правил."
    scope = f"Рублёвые выпуски, доступные {'квалифицированному' if declaration and declaration.qualified_investor else 'неквалифицированному'} инвестору в T‑Invest"
    if rules:
        scope += f"; горизонт {rules.horizon_months} мес., рейтинг от {rules.min_rating}, исключения отраслей из профиля"
    if asked_end:
        scope += f", погашение до {end.strftime('%d.%m.%Y')}"
    notes = (f"{scope}. Срез {today.isoformat()}. В каталоге {len(catalog)}, после фильтров {len(candidates)}, с опубликованными ценой и доходностью {len(priced)}. "
             "Сортировка по показателю доходности T‑Invest; источник не уточняет его вид и время котировки. Выпуски без числовой доходности или положительной цены исключены. "
             "Доходности разных видов, купонов и сроков не являются полностью сопоставимыми.")
    local_tools.call("publish_table", {"title": "Облигации по максимальной и минимальной доходности" if both else f"Облигации: {'минимальная' if low else 'максимальная'} доходность", "columns": ["Список", "Место", "Выпуск", "ISIN", "Доходность к погашению, %", "Цена, % номинала", "Погашение"], "rows": rows, "notes": notes,
        "instrument_ids": [f"{r.get('ticker')}_{r.get('classCode')}" for _, items in groups for r in items]})
    sizes = "; ".join(f"{label.lower()} доходность — {len(items)} выпусков" for label, items in groups)
    what = "ОФЗ" if kind == "ofz" else "Облигации компаний" if kind == "corporate" else "Выпуски"
    top = groups[0][1][:3]
    lead = f"{what} с {'наибольшей' if groups[0][0] == 'Максимальная' else 'наименьшей'} доходностью к погашению: " + "; ".join(
        f"{r.get('name')} — {str(round(float(r['yield']), 2)).replace('.', ',')}%, цена {str(round(float(r['price']), 2)).replace('.', ',')}% номинала, "
        f"погашение {str(r.get('maturityDate', ''))[8:10]}.{str(r.get('maturityDate', ''))[5:7]}.{str(r.get('maturityDate', ''))[:4]}"
        for r in top) + "."
    answer = (f"{lead}\n\nВсе списки в таблице ({sizes}) — среди {len(priced)} выпусков с котировками, флоатеры не сравниваю.\n\n{scope}.")
    if any(len(items) < count for _, items in groups):
        answer += f" Под условия подошло меньше {count} бумаг; показаны все найденные."
    if both and len(priced) < count * 2:
        answer += " При небольшой выборке списки могут пересекаться."
    return answer + "\n\nВысокая доходность может отражать повышенный кредитный риск или особенности выпуска. Для оценки покупки нужно проверить рейтинг, оферту, амортизацию и ликвидность."


async def best_yield_issue(*, gateway, knowledge, declaration, question: str) -> str | None:
    """Название самого доходного торгуемого выпуска по запросу; у компаний — с рейтингом не ниже профиля."""

    today = date.today()
    kind = discovery_filters(question, today)["kind"]
    catalog = await gateway.full_bond_catalog({"currency": "rub", "instrumentStatus": "INSTRUMENT_STATUS_BASE",
                                               "maturityDateFrom": (today + timedelta(days=30)).isoformat(),
                                               "perpetualFlag": False, "responseView": ["FULL"]})
    rows = [r for r in catalog if all(_identity(r)) and r.get("apiTradeAvailableFlag", True) and not r.get("requiredTests")
            and not r.get("floatingCouponFlag") and not (r.get("forQualInvestorFlag") and not (declaration and declaration.qualified_investor))
            and str((r.get("nominal") or {}).get("currency", "rub")).lower() == "rub"
            and not ((kind == "ofz" and not _is_ofz(r)) or (kind == "corporate" and _is_ofz(r)))]
    market: dict = {}
    for result in await market_batches(gateway, ["_".join(_identity(r)) for r in rows]):
        market.update(_market_rows(_mcp_data(result)))
    priced = sorted(((sane_yield(market.get(_identity(r), {}).get("yield")), r) for r in rows), key=lambda x: x[0] or 0, reverse=True)
    floor = _rating_score(declaration.min_rating if declaration else "A-")
    for yld, row in priced[:30]:
        if yld is None:
            break
        if _is_ofz(row):
            return str(row.get("name"))
        try:
            payload = json.loads(await knowledge.call("lookup_credit_ratings", {"query": row.get("isin") or row.get("name")}))
        except Exception:  # noqa: BLE001
            continue
        rating = next((m for m in payload.get("matches", []) if isinstance(m, dict)), {})
        if _rating_score(str(rating.get("rating", ""))) >= floor:
            return str(row.get("name"))
    return None
