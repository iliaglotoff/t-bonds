"""Бегунок доходности: какие планы проверяет сборка и как из результатов раскладки выбирается итог."""

from bond_agent.yield_target import Plan, Result, candidates, gov_bounds, near_key, pick, reach, refine


def result(share, pivot, actual, spent=1.0, count=10):
    return Result(Plan(share, pivot), actual, spent, count)


def test_gov_bounds_follow_the_profile_and_stop_at_eighty():
    assert gov_bounds(0, 100, 20) == (0, 80)
    assert gov_bounds(0, 40, 20) == (0, 40)
    assert gov_bounds(50, 100, 60) == (50, 80)
    assert gov_bounds(90, 100, 90) == (90, 90)
    assert gov_bounds(0, 0, 0) == (0, 0)


def test_candidates_cover_ofz_shares_and_company_yields_inside_the_bounds():
    plans = candidates([16.0, 18.0, 20.0], (0, 40), 12, floor=None)
    assert [p.share for p in plans if p.pivot is None] == [0, 5, 10, 12, 15, 20, 25, 30, 35, 40]
    assert {p.pivot for p in plans} == {None, 16.0, 18.0, 20.0}
    assert all(0 <= p.share <= 40 for p in plans)
    assert {p.share for p in candidates([18.0], (30, 80), 40)} >= {30, 40, 80}
    many = candidates([10 + i / 10 for i in range(100)], (0, 0), 0)
    assert len({p.pivot for p in many}) == 11 and {10.0, 19.9} <= {p.pivot for p in many}


def test_companies_below_ofz_are_never_the_way_to_a_lower_yield():
    assert {p.pivot for p in candidates([9.0, 16.0, 18.0], (0, 80), 20, floor=14.9)} == {None, 16.0, 18.0}
    queue = sorted([(9.0, "Низкая"), (16.0, "Надёжная"), (18.0, "Средняя")], key=lambda c: near_key(c[0], c[1], 15.0, 14.9))
    assert [name for _, name in queue] == ["Надёжная", "Средняя", "Низкая"]


def test_refine_tries_the_neighbouring_ofz_shares_of_the_best_plan():
    assert [p.share for p in refine(Plan(20, 17.5), (0, 80))] == [16, 17, 18, 19, 21, 22, 23, 24]
    assert all(p.pivot == 17.5 for p in refine(Plan(20, 17.5), (0, 80)))
    assert [p.share for p in refine(Plan(0), (0, 80))] == [1, 2, 3, 4]


def test_equal_yields_prefer_the_profile_companies_and_a_share_near_the_profile():
    results = [result(20, None, 17.42), result(35, None, 16.98), result(20, 17.0, 17.02), result(5, 16.5, 17.0)]
    assert pick(results, 17.0, 20, 10).plan == Plan(35, None)      # те же компании, больше ОФЗ
    assert pick(results, 17.4, 20, 10).plan == Plan(20, None)
    assert pick(results[2:], 17.0, 20, 10).plan == Plan(20, 17.0)   # из равных — доля ближе к профилю


def test_unreachable_target_gives_the_nearest_portfolio():
    results = [result(0, 20.0, 19.6), result(20, None, 17.4), result(80, None, 15.2)]
    assert pick(results, 30.0, 20, 10).actual == 19.6
    assert pick(results, 1.0, 20, 10).actual == 15.2
    assert pick([], 17.0, 20, 10) is None


def test_plans_that_miss_the_profile_do_not_win_on_yield():
    results = [result(20, None, 17.4), result(60, 16.0, 16.0, count=4), result(60, 16.2, 16.0, spent=0.5),
               result(55, None, 16.3)]
    assert pick(results, 16.0, 20, 10).plan == Plan(55, None)   # мало бумаг и неполная сумма — не решение
    assert reach(results, 20, 10) == (16.3, 17.4, 17.4)


def test_small_purchase_is_judged_by_what_it_can_buy():
    # На несколько лотов минимум выпусков профиля недостижим: планы сравниваются между собой.
    results = [result(20, None, 18.76, count=5), result(80, None, 15.23, count=5), result(0, 19.0, 19.66, count=5)]
    assert reach(results, 20, 10) == (15.3, 19.6, 18.8)
    assert pick(results, 19.6, 20, 10).actual == 19.66


def test_reach_rounds_inside_the_real_range():
    low, high, base = reach([result(80, None, 15.02), result(20, None, 18.53), result(0, 19.1, 18.91)], 20, 10)
    assert (low, high, base) == (15.1, 18.9, 18.5)
    assert reach([result(20, None, 16.04)], 20, 10) == (16.0, 16.0, 16.0)
    assert reach([], 20, 10) is None


def test_profile_build_is_the_yardstick_on_a_few_lots():
    # 4 085 ₽: профиль покупает четыре доходные бумаги, планы с ОФЗ — пять подешевле. Профильный план не слабый.
    results = [result(0, None, 27.56, count=4), result(40, None, 22.1, count=5), result(80, None, 16.2, count=5),
               result(0, 16.9, 16.9, count=5), result(0, 30.0, 27.9, count=2)]
    assert reach(results, 0, 10) == (16.2, 27.5, 27.5)          # «по профилю» — то, что даёт обычная сборка
    assert pick(results, 27.5, 0, 10).plan == Plan(0, None)
    assert pick(results, 30.0, 0, 10).plan == Plan(0, None)      # две бумаги вместо четырёх — не решение
