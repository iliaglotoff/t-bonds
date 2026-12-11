"""Целевая доходность покупки по профилю: какая доля ОФЗ и какой порядок компаний на неё выводят.

Клиент двигает бегунок доходности в конструкторе. Рамку профиля бегунок не трогает: порог рейтинга,
лимит на компанию и границы доли ОФЗ остаются прежними. Меняются два рычага, которые профиль
оставляет свободными: доля ОФЗ внутри её границ и порядок, в котором берутся подходящие компании.

Здесь нет оценок «на глаз». Сборка раскладывает каждый план по целым лотам на сумму клиента тем же
кодом, что и обычную покупку, и приносит сюда результаты: какая доходность получилась, сколько денег
вложено и сколько бумаг куплено. Модуль предлагает планы и выбирает из результатов. Поэтому диапазон
бегунка и итог сборки сходятся и на большой сумме, и на покупке в несколько лотов.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# Выше этой доли ОФЗ бегунок не уводит, даже когда профиль верхней границы не ставит:
# иначе покупка «по профилю» превратилась бы в покупку одних ОФЗ.
MAX_GOV_SHARE = 80.0
# Шаг доли ОФЗ в первом переборе, п.п.; вокруг лучшего плана доля уточняется по одному пункту.
SHARE_STEP = 5
# Столько опорных доходностей компаний перебирает подбор.
MAX_PIVOTS = 10
# Доходности, которые отличаются меньше чем на столько п.п., для клиента равны: из равных
# берётся план ближе к профилю.
BUCKET = 0.1
# План, который вкладывает заметно меньше денег, чем лучший, не считается достижением цели.
MIN_SPENT = 0.9


@dataclass(frozen=True)
class Plan:
    """План покупки: доля ОФЗ и порядок компаний.

    pivot is None — компании идут в порядке профиля; иначе первыми идут те, чья доходность ближе к pivot.
    """

    share: float
    pivot: float | None = None


@dataclass(frozen=True)
class Result:
    """Что дала настоящая раскладка плана по лотам."""

    plan: Plan
    actual: float   # доходность корзины, %
    spent: float    # вложенная доля суммы покупки, 0…1
    count: int      # куплено выпусков


def gov_bounds(gov_min: float, gov_max: float, profile_share: float) -> tuple[float, float]:
    """Границы доли ОФЗ для бегунка: границы профиля, но не выше MAX_GOV_SHARE сверх нужного профилю."""

    low = max(0.0, min(gov_min, gov_max))
    high = max(low, profile_share, min(gov_max, MAX_GOV_SHARE))
    return low, max(low, min(high, gov_max))


def near_key(yield_pct: float, issuer: str, pivot: float, floor: float | None) -> tuple:
    """Место компании в очереди под опорную доходность: ближе к pivot — раньше.

    Компания с доходностью ниже ОФЗ идёт последней: ради надёжности берут ОФЗ, а не её.
    """

    return (floor is not None and yield_pct < floor, round(abs(yield_pct - pivot), 4), -yield_pct, issuer)


def _shares(bounds: tuple[float, float], profile_share: float, step: int = SHARE_STEP) -> list[float]:
    low, high = bounds
    grid = {float(v) for v in range(math.ceil(low), math.floor(high) + 1) if v % step == 0} | {low, high}
    if low <= profile_share <= high:
        grid.add(profile_share)
    return sorted(grid)


def _pivots(company_yields: list[float], floor: float | None) -> list[float]:
    values = sorted({round(y, 2) for y in company_yields if floor is None or y >= floor})
    if len(values) <= MAX_PIVOTS:
        return values
    step = (len(values) - 1) / (MAX_PIVOTS - 1)
    return sorted({values[round(i * step)] for i in range(MAX_PIVOTS)})


def candidates(company_yields: list[float], bounds: tuple[float, float], profile_share: float,
               floor: float | None = None) -> list[Plan]:
    """Планы для первого перебора: доли ОФЗ по сетке при компаниях профиля и при каждой опорной доходности."""

    shares = _shares(bounds, profile_share)
    plans = [Plan(share) for share in shares]
    for pivot in _pivots(company_yields, floor):
        plans.extend(Plan(share, pivot) for share in shares)
    return plans


def refine(plan: Plan, bounds: tuple[float, float]) -> list[Plan]:
    """Соседние доли ОФЗ вокруг лучшего плана: первый перебор идёт с шагом SHARE_STEP."""

    low, high = bounds
    around = {float(v) for v in range(math.ceil(plan.share) - SHARE_STEP + 1, math.floor(plan.share) + SHARE_STEP)}
    return [Plan(share, plan.pivot) for share in sorted(around) if low <= share <= high and share != plan.share]


def _profile(results: list[Result], profile_share: float) -> Result:
    """Результат сборки ровно по профилю: компании профиля и его доля ОФЗ."""

    plain = [r for r in results if r.plan.pivot is None]
    return min(plain or results, key=lambda r: abs(r.plan.share - profile_share))


def _weak(results: list[Result], min_issues: int, profile_share: float) -> dict[Plan, tuple[bool, bool]]:
    """Планы, которые добирают цель ценой профиля: бумаг меньше нужного или деньги остались лежать.

    Мерило — сама сборка по профилю: столько бумаг и столько вложенных денег, сколько даёт она,
    клиент получил бы и без бегунка. На покупке в несколько лотов минимум выпусков профиля недостижим,
    и план с пятью бумагами не делает слабым профильный с четырьмя.
    """

    base = _profile(results, profile_share)
    need = min(min_issues, base.count)
    return {r.plan: (r.count < need, r.spent < MIN_SPENT * base.spent) for r in results}


def pick(results: list[Result], target: float, profile_share: float, min_issues: int) -> Result | None:
    """Результат, ближайший к цели клиента.

    Из результатов, равных для клиента по доходности, берётся план ближе к профилю: сначала те же
    компании с другой долей ОФЗ, затем другой порядок компаний. Недостижимая цель даёт ближайший
    портфель.
    """

    if not results:
        return None
    weak = _weak(results, min_issues, profile_share)

    def rank(r: Result) -> tuple:
        error = abs(r.actual - target)
        return (*weak[r.plan], round(error / BUCKET), r.plan.pivot is not None,
                abs(r.plan.share - profile_share), error)
    return min(results, key=rank)


def reach(results: list[Result], profile_share: float, min_issues: int) -> tuple[float, float, float] | None:
    """Наименьшая, наибольшая и «по профилю» доходность, до которых доходит бегунок, с шагом 0,1."""

    if not results:
        return None
    weak = _weak(results, min_issues, profile_share)
    solid = [r for r in results if not any(weak[r.plan])] or results
    base = _profile(results, profile_share).actual
    low = math.ceil(min(r.actual for r in solid) * 10 - 1e-9) / 10
    high = math.floor(max(r.actual for r in solid) * 10 + 1e-9) / 10
    if high < low:
        low = high = round(base, 1)
    return low, high, min(high, max(low, round(base, 1)))
