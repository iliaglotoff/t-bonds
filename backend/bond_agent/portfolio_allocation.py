"""Whole-lot allocation for a bond purchase under a confirmed profile."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING

from .bond_research import RATING_ORDER

ZERO = Decimal(0)
FULL = Decimal(100)

# Suggested upper targets for a new purchase. Explicit profile bounds take priority.
_GOVERNMENT_TARGETS = {
    "conservative": 60,
    "moderate_conservative": 30,
    "rational": 20,
    "moderate_aggressive": 10,
    "aggressive": 0,
    "super_aggressive": 0,
    "professional": 0,
}
_RATING_TARGETS = (("AAA", 60), ("AA-", 30), ("A+", 20), ("A-", 10))


def government_target(
    profile_type: str | None, rating: str, floor: Decimal, ceiling: Decimal
) -> Decimal:
    # The assessed profile is authoritative. Older declarations only store a rating floor.
    target = _GOVERNMENT_TARGETS.get(profile_type)
    if target is None:
        score = RATING_ORDER.get(rating, RATING_ORDER["A-"])
        target = next(
            (value for grade, value in _RATING_TARGETS if score >= RATING_ORDER[grade]),
            0,
        )
    return min(ceiling, max(floor, Decimal(target)))


@dataclass(frozen=True)
class PurchaseLot:
    issuer: str
    price: Decimal
    max_lots: int
    government: bool


def _fill(
    ranked: list[tuple[int, PurchaseLot]],
    budget: Decimal,
    max_issues: int,
    issuer_limits: dict[str, Decimal],
) -> tuple[dict[int, int], Decimal]:
    """Open distinct positions first, then spread remaining money across them."""
    selected: list[tuple[int, PurchaseLot]] = []
    quantities: dict[int, int] = {}
    by_issuer: dict[str, Decimal] = {}
    left = budget

    def buy(index: int, lot: PurchaseLot, amount: Decimal) -> None:
        nonlocal left
        spent = by_issuer.get(lot.issuer, ZERO)
        room = left if lot.government else min(left, issuer_limits[lot.issuer] - spent)
        quantity = min(
            lot.max_lots - quantities.get(index, 0), int(min(amount, room) // lot.price)
        )
        if quantity > 0:
            quantities[index] = quantities.get(index, 0) + quantity
            cost = lot.price * quantity
            left -= cost
            by_issuer[lot.issuer] = spent + cost

    seen: set[str] = set()
    second_issues: dict[str, tuple[int, PurchaseLot]] = {}
    first_issues = []
    for index, lot in ranked:
        if lot.government or lot.issuer not in seen:
            first_issues.append((index, lot))
            seen.add(lot.issuer)
        else:
            second_issues.setdefault(lot.issuer, (index, lot))

    for index, lot in [*first_issues, *second_issues.values()]:
        if len(selected) >= max_issues:
            break
        buy(index, lot, lot.price)
        if index in quantities:
            selected.append((index, lot))

    # Re-equalize as caps and indivisible lots leave unallocated cash. Each pass buys
    # at least one lot and distributes at least a fair share where liquidity allows it.
    while left > 0:
        affordable = [
            (i, lot)
            for i, lot in selected
            if quantities[i] < lot.max_lots
            and lot.price <= left
            and (
                lot.government
                or lot.price <= issuer_limits[lot.issuer] - by_issuer[lot.issuer]
            )
        ]
        if not affordable:
            break
        affordable.sort(
            key=lambda item: (
                item[1].price * quantities[item[0]]
                if item[1].government
                else by_issuer[item[1].issuer]
            )
        )
        share = left / len(affordable)
        for index, lot in affordable:
            buy(index, lot, max(lot.price, share))
    return quantities, budget - left


def _positions(pool: list[tuple[int, PurchaseLot]], cash: Decimal, limit: int, skip: set[str]) -> int:
    """How many positions the cheapest lots of `pool` open with `cash`: one per company, every OFZ issue counts.

    `pool` is sorted by price. Companies in `skip` are already taken.
    """
    count = 0
    seen = set(skip)
    for _, lot in pool:
        if count >= limit or lot.price > cash:
            break  # sorted by price: nothing later fits either
        if not lot.government and lot.issuer in seen:
            continue
        cash -= lot.price
        count += 1
        if not lot.government:
            seen.add(lot.issuer)
    return count


def frugal_order(
    items: list[tuple[int, PurchaseLot]], cash: Decimal, limit: int, issuer_limits: dict[str, Decimal]
) -> list[tuple[int, PurchaseLot]]:
    """Preference order that still opens as many positions as the cheapest lots would.

    A small budget cannot buy the profile's number of issues in preference order: the first lots
    are too expensive. Sorting by price raises the count but drops the order, and with it the yield:
    on 4 085 roubles the basket took the five cheapest bonds, not the best five. Here each place
    goes to the first lot in preference order that leaves enough money for the remaining places.
    """
    usable = [
        (i, lot) for i, lot in items
        if lot.price > ZERO and (lot.government or lot.price <= issuer_limits.get(lot.issuer, ZERO))
    ]
    by_price = sorted(usable, key=lambda item: item[1].price)
    places = _positions(by_price, cash, limit, set())
    chosen: list[tuple[int, PurchaseLot]] = []
    taken: set[int] = set()
    issuers: set[str] = set()
    for index, lot in usable:
        if len(chosen) >= places:
            break
        if lot.price > cash or (not lot.government and lot.issuer in issuers):
            continue
        rest = [item for item in by_price if item[0] != index and item[0] not in taken]
        skip = issuers | ({lot.issuer} if not lot.government else set())
        if _positions(rest, cash - lot.price, places - len(chosen) - 1, skip) >= places - len(chosen) - 1:
            chosen.append((index, lot))
            taken.add(index)
            cash -= lot.price
            if not lot.government:
                issuers.add(lot.issuer)
    return chosen + [item for item in items if item[0] not in taken]


def allocate_profile_lots(
    lots: list[PurchaseLot],
    budget: Decimal,
    issuer_limits: dict[str, Decimal],
    *,
    min_issues: int,
    max_issues: int,
    target: Decimal,
    floor: Decimal,
    ceiling: Decimal,
) -> list[int]:
    """Choose quantities in preference order. The caller verifies the hard bounds."""
    governments = [(i, lot) for i, lot in enumerate(lots) if lot.government]
    companies = [(i, lot) for i, lot in enumerate(lots) if not lot.government]

    def allocate(governments, companies) -> dict[int, int]:
        if target == FULL:
            return _fill(governments, budget, max_issues, issuer_limits)[0]
        if target == ZERO or not governments:
            return _fill(companies, budget, max_issues, issuer_limits)[0]

        # Reserve issue slots and money for the corporate part before spending on OFZ.
        gov_slots = min(
            len(governments),
            max_issues - 1,
            int((max_issues * target / FULL).to_integral_value(rounding=ROUND_CEILING)),
        )
        _, corporate_seed = _fill(
            companies,
            budget * (FULL - target) / FULL,
            max_issues - gov_slots,
            issuer_limits,
        )
        # With scarce corporates and an explicit OFZ cap, OFZ shrink proportionally to the suggested mix and the
        # rest stays cash. Without a cap the gap is filled with OFZ instead of being left idle.
        # Manual test of 3 December 2026: a conservative profile without a cap invested 30 341 of 98 500 RUB.
        room = budget - corporate_seed
        target_cash = room if ceiling == FULL else min(room, corporate_seed * target / (FULL - target))
        ofz, gov_cost = _fill(governments, target_cash, gov_slots, issuer_limits)
        if floor > ZERO and FULL * gov_cost < floor * (corporate_seed + gov_cost):
            # For a required minimum, give a whole lot room to round up, subject to the hard cap.
            hard_cash = (
                room
                if ceiling == FULL
                else min(room, corporate_seed * ceiling / (FULL - ceiling))
            )
            next_lot = min(lot.price for _, lot in governments)
            ofz, gov_cost = _fill(
                governments,
                min(hard_cash, target_cash + next_lot),
                gov_slots,
                issuer_limits,
            )
        corp_cash = budget - gov_cost
        if floor > ZERO:
            corp_cash = min(corp_cash, gov_cost * (FULL - floor) / floor)
        corporate, _ = _fill(companies, corp_cash, max_issues - len(ofz), issuer_limits)
        return {**corporate, **ofz}

    def within_ofz_bounds(plan: dict[int, int]) -> bool:
        total = sum((lots[i].price * qty for i, qty in plan.items()), ZERO)
        government = sum(
            (lots[i].price * qty for i, qty in plan.items() if lots[i].government), ZERO
        )
        return floor * total <= FULL * government <= ceiling * total

    def compliant(plan: dict[int, int]) -> bool:
        total = sum((lots[i].price * qty for i, qty in plan.items()), ZERO)
        government = sum(
            (lots[i].price * qty for i, qty in plan.items() if lots[i].government), ZERO
        )
        return (
            len(plan) >= min_issues
            and floor * total <= FULL * government <= ceiling * total
        )

    plan = allocate(governments, companies)
    if not compliant(plan):
        # Expensive first choices can leave too few funded issues even when cheaper
        # eligible issues fit. Retry without relaxing any filter: first keeping the preference
        # order where the money allows, then strictly cheapest first. The retry with more issues
        # wins; on a tie the one that kept the order does.
        corporate_cash = budget if target == ZERO or not governments else budget * (FULL - target) / FULL
        government_cash = budget if not companies or target == FULL else budget * target / FULL
        retries = [
            allocate(frugal_order(governments, government_cash, max_issues, issuer_limits),
                     frugal_order(companies, corporate_cash, max_issues, issuer_limits)),
            allocate(sorted(governments, key=lambda item: item[1].price),
                     sorted(companies, key=lambda item: item[1].price)),
        ]
        best = None
        for alternative in retries:
            if compliant(alternative) or (within_ofz_bounds(alternative) and len(alternative) > len(plan)):
                if best is None or (compliant(alternative), len(alternative)) > (compliant(best), len(best)):
                    best = alternative
        if best is not None:
            plan = best
    return [plan.get(index, 0) for index in range(len(lots))]


def top_up_for_issues(
    lots: list[tuple[str, Decimal, bool]],
    *,
    min_issues: int,
    issuer_share: Decimal | None,
    cash: Decimal,
    reserve: Decimal,
    more_issuers: bool = False,
    step: Decimal = Decimal(100),
) -> Decimal | None:
    """How much cash to add so the profile's minimum number of issues fits.

    `lots` are (issuer, price of one lot, is government) for every eligible issue.
    One issue per company counts, every government issue counts. The budget has to
    cover the cheapest `min_issues` of them, and one company lot has to fit into the
    issuer share of that budget. Returns None when money is not what is missing.

    The builder stops checking ratings once it has enough companies, so `lots` can hold
    fewer issues than the market offers. `more_issuers` says unchecked companies remain;
    the missing issues are then priced like the most expensive known one.
    """
    cheapest: dict[str, Decimal] = {}
    prices: list[tuple[Decimal, bool]] = []
    for issuer, price, government in lots:
        if price <= ZERO:
            continue
        if government:
            prices.append((price, True))
        elif issuer not in cheapest or price < cheapest[issuer]:
            cheapest[issuer] = price
    prices += [(price, False) for price in cheapest.values()]
    if min_issues <= 0 or not prices or (len(prices) < min_issues and not more_issuers):
        return None
    if len(prices) < min_issues:
        prices += [(max(price for price, _ in prices), False)] * (min_issues - len(prices))
    chosen = sorted(prices, key=lambda item: item[0])[:min_issues]
    budget = sum((price for price, _ in chosen), ZERO)
    companies = [price for price, government in chosen if not government]
    if companies and issuer_share is not None and ZERO < issuer_share < FULL:
        budget = max(budget, max(companies) * FULL / issuer_share)
    missing = budget / (1 - reserve) - cash
    if missing <= ZERO:
        return None
    return (missing / step).to_integral_value(rounding=ROUND_CEILING) * step

