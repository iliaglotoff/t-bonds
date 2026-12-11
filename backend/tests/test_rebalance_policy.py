from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
import random

import pytest

from bond_agent.declaration import Instruction, InvestmentDeclaration
from bond_agent.monitor import Account, Holding
from bond_agent.rebalance_policy import (
    BondSnapshot, NewsRiskSignal, RebalancePolicy, make_rebalance_decision, news_penalty,
)

NOW = datetime(2026, 11, 23, 12, tzinfo=timezone.utc)


def bond(i=0, **kwargs):
    return replace(BondSnapshot(instrument_id=f"B{i}_TQCB", name=f"Компания{i} 001Р-01", issuer=f"компания{i}",
        rating="A", maturity=date(2028, 11, 20), nominal=D(1000), accrued=D(10),
        bid_pct=D("99.9"), ask_pct=D(100), bid_lots=10000, ask_lots=10000,
        daily_volume_lots=D(100000), quoted_at=NOW, yield_pct=18, benchmark_yield_pct=16), **kwargs)


def holding(b, quantity):
    return Holding(uid=b.instrument_id, instrument_id=b.instrument_id, name=b.name,
                   quantity=quantity, unit=b.unit("buy"), lot=b.lot, nominal=b.nominal, maturity=b.maturity)


def profile(**kwargs):
    return InvestmentDeclaration(confirmed=True, **kwargs)


def plan(account, bonds, declaration=None, **kwargs):
    return make_rebalance_decision(account, declaration or profile(), bonds, now=NOW, **kwargs)


def test_cash_only_targets_a_band_and_equal_issuers_not_highest_yield():
    bonds = [bond(i, rating=["A-", "A", "A+"][i % 3]) for i in range(10)]
    bonds += [bond(11, rating="BBB+", yield_pct=24), bond(12, rating="AAA", yield_pct=17)]
    result = plan(Account("s", D(100000)), bonds)
    assert result.stage == "cash" and len(result.actions) == 10
    assert {a.instrument_id for a in result.actions} == {b.instrument_id for b in bonds[:10]}
    assert set(result.targets.values()) == {D(9850)}
    assert sum(D(str(a.amount_rub)) for a in result.actions) < D(98500)
    assert all(a.limit_price_pct == D(100) for a in result.actions)


def test_stricter_profile_is_not_weakened_to_a():
    bonds = [bond(0), bond(1, rating="AA-"), bond(2, rating="AAA")]
    result = plan(Account("s", D(100000)), bonds, profile(min_rating="AA-"))
    assert {a.instrument_id for a in result.actions} == {bonds[1].instrument_id, bonds[2].instrument_id}


def test_two_issues_of_one_company_share_single_cap():
    b = bond()
    another = bond(1, name="Компания0 002Р-01", issuer=b.issuer)
    other = bond(2)
    account = Account("s", D(80000), [holding(b, 7), holding(another, 1)])
    result = plan(account, [b, another, other])
    purchases = sum(D(str(a.amount_rub)) for a in result.actions if a.name.startswith("Компания0"))
    assert account.holdings[0].value + account.holdings[1].value + purchases <= account.total * D(".1")


def test_balanced_portfolio_and_small_drift_do_not_generate_turnover():
    bonds = [bond(i) for i in range(10)]
    account = Account("s", D(2000), [holding(b, 9) for b in bonds])
    result = plan(account, bonds)
    assert not result.actions
    moved = [replace(b, ask_pct=D("100.1"), bid_pct=D(100)) for b in bonds]
    assert not plan(account, moved).actions


@pytest.mark.parametrize("change", [
    {"rating": ""}, {"rating": "BBB+"}, {"allowed": False}, {"simple_cashflows": False},
    {"quoted_at": NOW - timedelta(seconds=301)}, {"quoted_at": NOW + timedelta(seconds=1)},
    {"bid_pct": D(90)}, {"daily_volume_lots": D(0)}, {"ask_lots": 0},
    {"yield_pct": None}, {"yield_pct": float("nan")}, {"yield_pct": 30},
    {"maturity": date(2036, 1, 1)}, {"maturity": date(2026, 12, 1)},
])
def test_no_buy_on_bad_data_or_ineligible_instrument(change):
    assert not plan(Account("s", D(100000)), [bond(**change)]).actions


def test_small_budget_and_whole_lots_never_exceed_money():
    assert not plan(Account("s", D(19)), [bond()]).actions
    b = bond(lot=10)
    result = plan(Account("s", D(200000)), [b])
    assert result.actions[0].quantity % 10 == 0
    assert result.actions[0].quantity == result.actions[0].lots * 10


def test_liquidity_volume_and_top_of_book_limit_the_trade():
    b = bond(daily_volume_lots=D(30), ask_lots=5)
    result = plan(Account("s", D(100000)), [b], profile(liquidity_limit_pct_of_daily_turnover=10))
    assert result.actions[0].lots == 3
    result = plan(Account("s", D(100000)), [replace(b, ask_lots=2)])
    assert result.actions[0].lots == 2


@pytest.mark.parametrize(("ask_lots", "volume", "expected"), [(3, 100000, 3), (100, 30, 3), (100, 100000, 79)])
def test_ofz_floor_and_topup_share_one_order_and_one_volume_limit(ask_lots, volume, expected):
    b = bond(name="ОФЗ 26241", issuer="офз", government=True, ask_lots=ask_lots, daily_volume_lots=D(volume))
    declaration = profile(min_gov_share_pct=20, max_gov_share_pct=80, liquidity_limit_pct_of_daily_turnover=10)
    result = plan(Account("s", D(100000)), [b], declaration)
    buy, = result.actions
    assert (buy.side, buy.instrument_id, buy.lots) == ("buy", b.instrument_id, expected)
    assert D(str(buy.amount_rub)) == b.unit("buy") * expected


@pytest.mark.parametrize("name", ["ОФЗ 26241", "Минфин 26241"])
def test_ofz_over_ceiling_sells_only_enough_and_rechecks_after_fill(name):
    b = bond(name=name, issuer="офз", government=True, accrued=D(0), bid_pct=D(100))
    declaration = profile(min_gov_share_pct=20, max_gov_share_pct=50)
    account = Account("s", D(10000), [holding(b, 90)])
    result = plan(account, [b, bond(1)], declaration)
    assert result.stage == "risk"
    sell, = result.actions
    assert (sell.side, sell.instrument_id, sell.lots) == ("sell", b.instrument_id, 41)
    assert "90,00%" in result.explanation(account.total) and "50,00%" in result.explanation(account.total)
    for filled, expected in [(3, 38), (41, 0)]:
        updated = Account("s", account.cash + D(filled) * b.unit("sell") * D(".999"), [holding(b, 90 - filled)])
        again = plan(updated, [b], declaration)
        assert [(a.side, a.lots) for a in again.actions] == ([("sell", expected)] if expected else [])


def test_ofz_ceiling_counts_all_issues_and_reports_uncovered_amount():
    first = bond(name="ОФЗ 26241", issuer="офз", government=True, lot=10, bid_lots=2)
    second = bond(1, name="ОФЗ 26252", issuer="офз", government=True, bid_lots=3)
    missing = bond(2, name="ОФЗ 26240", issuer="офз", government=True)
    account = Account("s", D(10100), [holding(first, 50), holding(second, 30), holding(missing, 10)])
    result = plan(account, [first, second], profile(max_gov_share_pct=0))
    assert result.stage == "risk"
    assert {(a.side, a.instrument_id, a.quantity) for a in result.actions} == {
        ("sell", first.instrument_id, 20), ("sell", second.instrument_id, 3)}
    assert "67 670,00 ₽" in result.explanation(account.total)


@pytest.mark.parametrize(("change", "floor", "reason"), [
    ({"bid_lots": 0}, 0, "спрос"),
    ({"quoted_at": NOW - timedelta(minutes=6)}, 0, "стакан"),
    ({"lot": 10}, 50, "целый лот"),
])
def test_ofz_ceiling_explains_why_sales_are_blocked(change, floor, reason):
    b = bond(name="ОФЗ 26241", issuer="офз", government=True, **change)
    account = Account("s", D(50000), [holding(b, 50)])
    result = plan(account, [b, bond(1)], profile(min_gov_share_pct=floor, max_gov_share_pct=50))
    assert result.stage == "risk" and not result.actions
    assert reason in result.explanation(account.total).lower()
    assert "250,00 ₽" in result.explanation(account.total)


def test_hard_breach_and_downgrade_merge_without_overselling():
    b = bond(rating="BBB+")
    account = Account("s", D(1000), [holding(b, 99)])
    result = plan(account, [b])
    assert result.stage == "risk" and len(result.actions) == 1
    assert result.actions[0].side == "sell" and result.actions[0].quantity == 99
    assert D(str(result.actions[0].amount_rub)) > account.total * D(".2")


def test_breach_without_liquidity_does_not_trigger_new_buys():
    bad = bond(rating="BBB+", bid_lots=0)
    result = plan(Account("s", D(20000), [holding(bad, 80)]), [bad, bond(1)])
    assert result.stage == "risk" and not result.actions


@pytest.mark.parametrize(("floor", "downgraded"), [("BBB+", "BBB"), ("BB", "BB-"), ("AA-", "A+")])
def test_filled_purchase_is_held_until_rating_falls_below_profile_floor(floor, downgraded):
    b = bond(rating=floor)
    declaration = profile(min_rating=floor)
    account = Account("s", D(100000))

    buy, = plan(account, [b], declaration).actions
    assert (buy.side, buy.instrument_id, buy.lots) == ("buy", b.instrument_id, 9)
    filled = Account("s", account.cash - D(str(buy.amount_rub)), [holding(b, buy.quantity)])

    unchanged = plan(filled, [b], declaration)
    assert unchanged.stage == "hold"
    assert not unchanged.actions

    below_floor = replace(b, rating=downgraded)
    assert not plan(account, [below_floor], declaration).actions
    breached = plan(filled, [below_floor], declaration)
    assert breached.stage == "risk"
    sell, = breached.actions
    assert (sell.side, sell.instrument_id, sell.lots) == ("sell", b.instrument_id, buy.lots)
    assert downgraded in sell.message and floor in sell.message


def test_cash_is_used_before_any_optional_sales():
    old = bond(rating="AA", yield_pct=15)
    targets = [bond(i) for i in range(1, 11)]
    result = plan(Account("s", D(100000), [holding(old, 5)]), [old, *targets])
    assert result.stage == "cash" and all(a.side == "buy" for a in result.actions)


def test_coupon_cash_reservations_and_deadline_are_respected():
    account = Account("s", D(100000))
    bonds = [bond(i) for i in range(10)]
    assert not plan(account, bonds, profile(coupon_policy="cash")).actions
    reserved = plan(account, bonds, reserved=D(90000))
    assert sum(D(str(a.amount_rub)) for a in reserved.actions) < D(10000)
    instruction = Instruction(text="Нужны деньги", kind="deadline", due_date=date(2026, 11, 30), amount_rub=95000)
    due = plan(account, bonds, profile(instructions=[instruction]))
    assert due.reserve_rub == 95000 and sum(D(str(a.amount_rub)) for a in due.actions) < 5000


def test_rotation_requires_net_benefit_and_never_spends_unfilled_sales():
    old = bond(rating="AA", yield_pct=15)
    new = bond(1, yield_pct=20)
    account = Account("s", D(1000), [holding(old, 200)])
    declaration = profile(max_issuer_share_pct=100, min_issues=1, switch_threshold_rub=100)
    result = plan(account, [old, new], declaration)
    assert result.stage == "rotation" and result.actions
    assert all(a.side == "sell" for a in result.actions)
    assert sum(D(str(a.amount_rub)) for a in result.actions) <= account.total * D(".2")
    assert not plan(account, [old, replace(new, yield_pct=15.1)], declaration).actions
    assert not plan(account, [old, new], declaration.model_copy(update={"switch_threshold_rub": 10000})).actions
    assert not plan(account, [old, replace(new, maturity=date(2027, 1, 1))], declaration).actions


def test_known_spread_is_not_compared_to_an_unverified_raw_yield():
    checked = bond(0, yield_pct=18, benchmark_yield_pct=16)
    unknown = bond(1, yield_pct=18.1, benchmark_yield_pct=None)
    result = plan(Account("s", D(100000)), [checked, unknown], profile(min_issues=1, max_issuer_share_pct=100))
    assert result.actions[0].instrument_id == checked.instrument_id


def test_rotation_evaluates_whole_plan_benefit_and_multiple_target_issuers():
    old = [bond(i, rating="AA", yield_pct=15) for i in range(10)]
    new = [bond(i, yield_pct=20) for i in range(10, 20)]
    account = Account("s", D(1000), [holding(b, 25) for b in old])
    declaration = profile(switch_threshold_rub=1500)
    result = plan(account, [*old, *new], declaration)
    assert result.stage == "rotation" and len(result.actions) >= 2
    assert sum(D(str(a.amount_rub)) for a in result.actions) <= account.total * D(".2")
    assert not plan(account, [*old, *new], declaration, policy=RebalancePolicy(max_rotation_pct=D(10))).actions


def test_future_news_hook_is_neutral_by_default_and_has_evidence_expiry():
    b = bond()
    signal = NewsRiskSignal(b.instrument_id, 99, .95, NOW, "https://www.cbr.ru/news/1")
    assert news_penalty(b, (signal,), NOW, RebalancePolicy()) == 0
    enabled = RebalancePolicy(news_enabled=True)
    assert news_penalty(b, (signal,), NOW, enabled) == 2
    for bad in [replace(signal, published_at=NOW - timedelta(days=8)), replace(signal, confidence=.2),
                replace(signal, source_url=""), replace(signal, published_at=NOW + timedelta(days=1))]:
        assert news_penalty(b, (bad,), NOW, enabled) == 0
    account = Account("s", D(100000))
    assert plan(account, [b]).actions == plan(account, [b], signals=(signal,)).actions


def test_no_confirmation_or_bad_profile_means_no_plan():
    for declaration in [profile().model_copy(update={"confirmed": False}), profile(min_rating="не знаю"), profile(min_rating="BAD")]:
        assert not plan(Account("s", D(100000)), [bond()], declaration).actions


def test_news_extension_changes_ranking_but_cannot_relax_credit_floor():
    first, second, bad = bond(0, yield_pct=18), bond(1, yield_pct=19), bond(2, rating="BBB+", yield_pct=25)
    signal = NewsRiskSignal(second.instrument_id, 2, .95, NOW, "https://www.cbr.ru/news/1")
    declaration = profile(min_issues=1, max_issuer_share_pct=100)
    account = Account("s", D(100000))
    assert plan(account, [first, second, bad], declaration).actions[0].instrument_id == second.instrument_id
    enabled = plan(account, [first, second, bad], declaration, policy=RebalancePolicy(news_enabled=True), signals=(signal,))
    assert enabled.actions[0].instrument_id == first.instrument_id and enabled.news_active


def test_seeded_portfolios_respect_budget_lots_and_single_execution_stage():
    rng = random.Random(731)
    for _ in range(120):
        bonds = [bond(i, lot=rng.choice([1, 2, 10]), rating=rng.choice(["A-", "A", "A+", "AA", "BBB+"]),
                      ask_lots=rng.randint(0, 100), bid_lots=rng.randint(0, 100)) for i in range(12)]
        holdings = [holding(b, rng.randint(0, 20) * b.lot) for b in bonds if rng.random() < .5]
        holdings = [h for h in holdings if h.quantity]
        account = Account("s", D(rng.randint(19, 100000)), holdings)
        result = plan(account, bonds)
        assert len({a.instrument_id for a in result.actions}) == len(result.actions)
        assert len({a.side for a in result.actions}) <= 1
        assert sum(D(str(a.amount_rub)) for a in result.actions if a.side == "buy") <= max(D(0), account.cash - result.reserve_rub)
        quantities = {h.instrument_id: h.quantity for h in holdings}
        for a in result.actions:
            b = next(b for b in bonds if b.instrument_id == a.instrument_id)
            assert a.quantity == a.lots * b.lot
            assert a.limit_price_pct == (b.bid_pct if a.side == "sell" else b.ask_pct)
            if a.side == "sell":
                assert a.quantity <= quantities[a.instrument_id]
            else:
                prior = sum(h.value for h in holdings if h.name.split()[0] == a.name.split()[0])
                assert prior + D(str(a.amount_rub)) <= account.total * D(".1")
