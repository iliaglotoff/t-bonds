"""Раскладка по лотам на небольшую сумму: число бумаг растёт, но не ценой доходности."""

from decimal import Decimal

from bond_agent.portfolio_allocation import PurchaseLot, allocate_profile_lots, frugal_order

D = Decimal

# Бумаги в порядке профиля (по доходности) с ценой лота, по корзинам реального счёта 2 декабря 2026 года;
# у каждой своя компания.
MARKET = [
    ("АФК Система P-23", 22.35, 995),
    ("Компания Б", 19.09, 903),
    ("Казахстан", 17.07, 758),
    ("ВСК", 16.76, 984),
    ("РЖД", 16.51, 882),
    ("Газпром нефть", 16.22, 656),
    ("ГПБ", 15.69, 536),
]


def lots():
    return [PurchaseLot(name, D(price), 4, False) for name, _, price in MARKET]


def bought(quantities):
    return [MARKET[i][0] for i, qty in enumerate(quantities) if qty]


def average_yield(quantities):
    spent = sum(MARKET[i][2] * qty for i, qty in enumerate(quantities))
    return sum(MARKET[i][1] * MARKET[i][2] * qty for i, qty in enumerate(quantities)) / spent


def allocate(budget):
    limits = {name: D(1001) for name, _, _ in MARKET}
    return allocate_profile_lots(lots(), D(budget), limits, min_issues=10, max_issues=12,
                                 target=D(0), floor=D(0), ceiling=D(100))


def test_small_budget_keeps_the_count_and_the_best_yields():
    quantities = allocate(4023)  # 4 085 ₽ минус запас на комиссию
    names = bought(quantities)
    assert len(names) == 5  # столько же бумаг, сколько дают самые дешёвые лоты
    assert {"АФК Система P-23", "Компания Б", "Казахстан"} <= set(names)
    # Самые дешёвые пять дали бы 16,6%: прежняя раскладка брала именно их.
    cheapest = [1 if name in {"ГПБ", "Газпром нефть", "Казахстан", "РЖД", "Компания Б"} else 0 for name, _, _ in MARKET]
    assert average_yield(quantities) > average_yield(cheapest) + 1


def test_frugal_order_leaves_money_for_every_place():
    items = list(enumerate(lots()))
    limits = {name: D(1001) for name, _, _ in MARKET}
    order = frugal_order(items, D(4023), 12, limits)
    first = [lot.issuer for _, lot in order[:5]]
    assert first == ["АФК Система P-23", "Компания Б", "Казахстан", "Газпром нефть", "ГПБ"]
    assert sum(lot.price for _, lot in order[:5]) <= D(4023)
    assert len(order) == len(items)  # остальные бумаги остаются в очереди за выбранными


def test_large_budget_is_untouched():
    quantities = allocate(100_000)
    assert len(bought(quantities)) == len(MARKET)  # денег хватает на всё: порядок профиля, без повторной раскладки
