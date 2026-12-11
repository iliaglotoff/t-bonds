"""Deterministic, cash-first, threshold rebalancing. No network or order submission.

Equal issuer targets and a maturity ladder deliberately avoid estimating a noisy
covariance matrix. Yield is a carry proxy, never a promised investment return.
Policy parameters are product defaults, not empirically calibrated constants.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from .bond_research import RATING_ORDER, _rating_grade, sane_yield, a_band_priority, band_priority, profile_band, spread_cap_pp
from .declaration import InvestmentDeclaration
from .monitor import Account, check_issuer_limit
from .monitor_store import EventAction
from .rebalance_summary import money, percent

D = Decimal
ZERO = D(0)
POLICY_VERSION = "profile-band-v4"


def _profile_floor(value: str) -> str:
    raw = value.strip().upper().translate(str.maketrans({"А": "A", "В": "B", "С": "C", "−": "-"}))
    raw = raw.removeprefix("RU").removesuffix("(RU)").removesuffix(".RU")
    return raw if raw in RATING_ORDER else ""


@dataclass(frozen=True)
class RebalancePolicy:
    target_grades: tuple[str, ...] = ("A-", "A", "A+")
    cash_reserve_pct: Decimal = D("1.5")
    drift_pp: Decimal = D("2")
    drift_relative: Decimal = D("0.20")
    max_rotation_pct: Decimal = D("20")
    fee_pct: Decimal = D("0.10")  # estimate per side, explicitly labelled in the plan
    slippage_pct: Decimal = D("0.05")
    max_spread_pct: Decimal = D("1.5")
    min_trade_rub: Decimal = D("500")
    max_quote_age_seconds: int = 300
    news_enabled: bool = False


@dataclass(frozen=True)
class NewsRiskSignal:
    """Future adapter contract: a bounded penalty backed by dated evidence.

    News must not upgrade a credit rating or relax any hard constraint. Disabled
    by default; stale, future-dated, unsupported and low-confidence signals are neutral.
    """
    instrument_id: str
    penalty_pp: float
    confidence: float
    published_at: datetime
    source_url: str


@dataclass(frozen=True)
class BondSnapshot:
    instrument_id: str
    name: str
    issuer: str
    rating: str
    maturity: date
    nominal: Decimal
    accrued: Decimal
    lot: int = 1
    bid_pct: Decimal = ZERO
    ask_pct: Decimal = ZERO
    bid_lots: int = 0
    ask_lots: int = 0
    daily_volume_lots: Decimal = ZERO
    quoted_at: datetime | None = None
    yield_pct: float | None = None
    benchmark_yield_pct: float | None = None
    government: bool = False
    currency: str = "rub"
    tradable: bool = True
    allowed: bool = True  # currency, excluded sectors, qualification, API tradability
    simple_cashflows: bool = True  # no floaters, amortisation or outstanding offers
    logo: str | None = None
    logo_color: str | None = None

    def unit(self, side: str) -> Decimal:
        return (self.ask_pct if side == "buy" else self.bid_pct) * self.nominal / 100 + self.accrued

    @property
    def spread_pct(self) -> Decimal:
        if self.bid_pct <= 0 or self.ask_pct < self.bid_pct:
            return D("Infinity")
        return (self.ask_pct - self.bid_pct) / ((self.ask_pct + self.bid_pct) / 2) * 100


@dataclass
class RebalanceDecision:
    actions: list[EventAction] = field(default_factory=list)
    targets: dict[str, Decimal] = field(default_factory=dict)  # issuer -> roubles
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    estimated_cost_rub: Decimal = ZERO
    reserve_rub: Decimal = ZERO
    stage: str = "hold"
    news_active: bool = False
    rating_floor: str | None = None

    @property
    def purpose(self) -> str:
        return {
            "cash": "Докупить бумаги, доля которых ниже цели",
            "risk": "Вернуть портфель в рамки профиля",
            "rotation": "Освободить деньги для замены бумаг",
        }.get(self.stage, "Проверить доли бумаг по профилю")

    def explanation(self, total: Decimal) -> str:
        targets = "; ".join(f"{name}: {percent(amount / total * 100, 1)}" for name, amount in self.targets.items()) if total > 0 else ""
        lines = list(self.notes)
        if self.rating_floor:
            lines.insert(0, f"Минимальный рейтинг корпоративных облигаций по профилю — {self.rating_floor}.")
        if targets:
            lines.append("Целевые доли счёта: " + targets + ".")
        lines += [f"Резерв денег: {money(self.reserve_rub)}. Оценка издержек этого этапа: {money(self.estimated_cost_rub)}.",
                  "Издержки: комиссия 0,10% за сторону, запас 0,05% и спред. Это оценка, налог и тариф брокера могут отличаться.",
                  "НКД включён в суммы. Доходность к погашению не гарантирует результат.",
                  "Новостной штраф включён в оценку кандидатов." if self.news_active else "Новости пока не участвуют в расчёте."]
        lines += list(dict.fromkeys(self.warnings))
        return "\n\n".join(lines)


def news_penalty(bond: BondSnapshot, signals: tuple[NewsRiskSignal, ...], now: datetime,
                 policy: RebalancePolicy) -> float:
    if not policy.news_enabled:
        return 0.0
    valid = [s.penalty_pp for s in signals if s.instrument_id == bond.instrument_id
             and math.isfinite(s.penalty_pp) and math.isfinite(s.confidence) and 0.8 <= s.confidence <= 1
             and s.published_at.tzinfo is not None and timedelta(0) <= now - s.published_at <= timedelta(days=7)
             and s.source_url.startswith("https://")]
    return min(2.0, max([0.0, *valid]))


def target_eligible(bond: BondSnapshot, profile: InvestmentDeclaration, today: date,
                    policy: RebalancePolicy = RebalancePolicy()) -> bool:
    floor = _profile_floor(profile.min_rating)
    grade = _rating_grade(bond.rating)
    if floor not in RATING_ORDER or not bond.allowed or not bond.simple_cashflows:
        return False
    if not 90 <= (bond.maturity - today).days <= round(profile.horizon_months * 365.25 / 12):
        return False
    if bond.government and profile.max_gov_share_pct <= 0:
        return False  # клиент запретил ОФЗ в профиле
    if not bond.government:
        if grade not in RATING_ORDER or RATING_ORDER[grade] < RATING_ORDER[floor]:
            return False
        if profile_band(floor) is None:
            if RATING_ORDER[floor] <= RATING_ORDER["A+"] and grade not in policy.target_grades:
                return False
        elif RATING_ORDER[grade] > RATING_ORDER["A+"]:
            return False
    if sane_yield(bond.yield_pct) is None:
        return False
    # Maturity-matched OFZ benchmark only. Never substitute a made-up base rate.
    margin = spread_cap_pp(grade) if grade else 3
    if not bond.government and bond.benchmark_yield_pct is not None and bond.yield_pct > bond.benchmark_yield_pct + margin:
        return False
    return True


def executable(bond: BondSnapshot, now: datetime, policy: RebalancePolicy) -> bool:
    return (bond.currency == "rub" and bond.tradable and bond.lot > 0 and bond.nominal.is_finite() and bond.nominal > 0
            and bond.accrued.is_finite() and bond.accrued >= 0
            and bond.bid_pct.is_finite() and bond.ask_pct.is_finite()
            and bond.daily_volume_lots.is_finite() and bond.daily_volume_lots > 0
            and bond.quoted_at is not None and bond.quoted_at.tzinfo is not None
            and 0 <= (now - bond.quoted_at).total_seconds() <= policy.max_quote_age_seconds
            and bond.spread_pct <= policy.max_spread_pct)


def make_rebalance_decision(account: Account, profile: InvestmentDeclaration,
                            bonds: list[BondSnapshot], *, now: datetime | None = None,
                            policy: RebalancePolicy = RebalancePolicy(), reserved: Decimal = ZERO,
                            signals: tuple[NewsRiskSignal, ...] = ()) -> RebalanceDecision:
    now = now or datetime.now(timezone.utc)
    result = RebalanceDecision()
    result.news_active = policy.news_enabled and any(news_penalty(b, signals, now, policy) > 0 for b in bonds)
    total = account.total
    floor = _profile_floor(profile.min_rating)
    if not profile.confirmed or not account.complete or floor not in RATING_ORDER or total <= 0:
        result.warnings.append("Нужны полный снимок счёта и подтверждённый профиль с распознанным рейтингом.")
        return result
    result.rating_floor = floor
    by_id = {b.instrument_id: b for b in bonds}
    held = {h.instrument_id: h for h in account.holdings}
    gov_holdings = [h for h in account.holdings if h.gov or
                    (h.instrument_id in by_id and by_id[h.instrument_id].government)]
    gov_value = sum((h.value for h in gov_holdings), ZERO)
    gov_min = D(str(profile.min_gov_share_pct)) / 100
    gov_max = D(str(profile.max_gov_share_pct)) / 100
    gov_target, gov_ceiling = total * gov_min, total * gov_max
    values: dict[str, Decimal] = {}
    for h in account.holdings:
        key = by_id[h.instrument_id].issuer if h.instrument_id in by_id else h.issuer.casefold()
        values[key] = values.get(key, ZERO) + h.value
    if any(h.instrument_id not in by_id for h in account.holdings):
        result.warnings.append("Часть позиций не удалось оценить: их состав сохранён, проверка риска неполная.")
    if any(h.instrument_id in by_id and h.lot != by_id[h.instrument_id].lot for h in account.holdings):
        result.warnings.append("Размер лота изменился во время проверки. Обновите снимок счёта.")
        return result
    result.reserve_rub = max(total * policy.cash_reserve_pct / 100, reserved)
    if profile.coupon_policy == "cash":
        result.reserve_rub = max(result.reserve_rub, account.cash)
    for instruction in profile.instructions:
        if (instruction.kind == "deadline" and instruction.due_date and instruction.amount_rub
                and 0 <= (instruction.due_date - now.date()).days <= 14):
            result.reserve_rub = max(result.reserve_rub, D(str(instruction.amount_rub)))
    available = max(ZERO, account.cash - result.reserve_rub)
    turnover_left = total * policy.max_rotation_pct / 100

    def action(b: BondSnapshot, side: str, lots: int, reason: str, *, mandatory: bool = False) -> EventAction | None:
        nonlocal turnover_left
        if not executable(b, now, policy):
            result.warnings.append(f"{b.name}: нет свежего ликвидного стакана или история объёма неполна; сделка не подготовлена.")
            return None
        liquidity_lots = int(b.daily_volume_lots * D(str(profile.liquidity_limit_pct_of_daily_turnover)) / 100)
        lots = min(lots, liquidity_lots, b.ask_lots if side == "buy" else b.bid_lots)
        lot_value = b.unit(side) * b.lot
        if side == "sell" and not mandatory:
            lots = min(lots, int(turnover_left / lot_value))
        if lots <= 0 or (not mandatory and lot_value * lots < policy.min_trade_rub):
            return None
        amount = lot_value * lots
        # Crossing half of the observed spread plus fee and an execution reserve.
        cost = amount * (policy.fee_pct + policy.slippage_pct + b.spread_pct / 2) / 100
        result.estimated_cost_rub += cost
        if side == "sell" and not mandatory:
            turnover_left -= amount
        price = b.ask_pct if side == "buy" else b.bid_pct
        return EventAction(side=side, name=b.name, instrument_id=b.instrument_id, quantity=lots * b.lot,
                           lots=lots, amount_rub=float(amount.quantize(D(".01"))), limit_price_pct=price,
                           logo=b.logo, logo_color=b.logo_color,
                           message=f"{reason}. Лимит: {'не выше' if side == 'buy' else 'не ниже'} {format(price, 'g').replace('.', ',')}% номинала.")

    # Hard constraints come first and do not depend on a speculative yield benefit.
    mandatory_lots: dict[str, int] = {}
    reasons: dict[str, str] = {}
    government_issuers = {h.issuer.lower() for h in gov_holdings}
    concentration = [f for f in check_issuer_limit(account, profile.max_issuer_share_pct)
                     if f.subject not in government_issuers]
    for finding in concentration:
        for a in finding.actions:
            mandatory_lots[a.instrument_id] = a.lots
            reasons[a.instrument_id] = "Снизить превышение лимита эмитента"
    for h in account.holdings:
        b = by_id.get(h.instrument_id)
        grade = _rating_grade(b.rating) if b else ""
        if b and not b.government and grade in RATING_ORDER and RATING_ORDER[grade] < RATING_ORDER[floor]:
            mandatory_lots[h.instrument_id] = h.lots
            reasons[h.instrument_id] = f"Рейтинг {grade} ниже минимального {floor} по профилю"
    if concentration and not mandatory_lots:
        result.stage = "risk"
        result.warnings.append("Превышен лимит компании, но целыми доступными лотами его не устранить. Новые покупки не подготовлены.")
    for instrument_id, lots in mandatory_lots.items():
        b = by_id.get(instrument_id)
        if b is None:
            result.warnings.append(f"{held[instrument_id].name}: нарушение требует проверки, свежих данных для продажи нет.")
            continue
        a = action(b, "sell", lots, reasons[instrument_id], mandatory=True)
        if a:
            result.actions.append(a)
            if a.lots < lots:
                result.warnings.append(f"{b.name}: объём ограничен ликвидностью; после исполнения нужна повторная проверка.")

    if gov_value > gov_ceiling:
        result.notes.append(f"Доля ОФЗ {percent(gov_value / total * 100)} превышает максимум "
                            f"{percent(gov_max * 100)} по профилю.")
        net_factor = 1 - policy.fee_pct / 100
        projected_total = total + sum((D(str(a.amount_rub)) * net_factor - held[a.instrument_id].unit * a.quantity
                                       for a in result.actions), ZERO)
        projected_gov = gov_value
        for h in sorted(gov_holdings, key=lambda h: (-h.value, h.instrument_id)):
            excess = projected_gov - projected_total * gov_max
            if excess <= 0:
                break
            b = by_id.get(h.instrument_id)
            if b is None or not executable(b, now, policy):
                result.warnings.append(f"{h.name} — нет свежего ликвидного стакана или данных об объёме торгов.")
                continue
            mark = h.unit * h.lot
            if mark <= 0:
                result.warnings.append(f"{h.name} — нет оценки стоимости позиции.")
                continue
            # Each sold lot removes its marked value from OFZ and replaces it with net bid proceeds.
            change = b.unit("sell") * b.lot * net_factor - mark
            needed = math.ceil(excess / (mark + gov_max * change))
            floor_room = int((projected_gov - projected_total * gov_min) / (mark + gov_min * change))
            lots = min(needed, h.lots, floor_room)
            if lots <= 0:
                result.warnings.append(f"{h.name} — нельзя продать целый лот в пределах диапазона профиля.")
                continue
            sale = action(b, "sell", lots, "Снизить долю ОФЗ до максимума профиля", mandatory=True)
            if sale:
                result.actions.append(sale)
                projected_gov -= mark * sale.lots
                projected_total += change * sale.lots
            if sale is None or sale.lots < lots:
                result.warnings.append(f"{h.name} — объём продажи ограничивают доступный спрос и лимит дневного оборота.")
        remaining = max(ZERO, projected_gov - projected_total * gov_max)
        result.notes.append(f"Расчётное превышение после предложенных продаж — {money(remaining)}."
                            if result.actions else f"Сейчас сверх лимита ОФЗ {money(remaining)}.")
    if concentration or mandatory_lots or gov_value > gov_ceiling:
        result.stage = "risk"
        if result.actions:
            result.notes.append("Сначала устранение нарушений профиля. Покупки рассчитаем после исполнения продаж и обновления остатка.")
        return result

    eligible = [b for b in bonds if target_eligible(b, profile, now.date(), policy) and executable(b, now, policy) and b.ask_lots > 0]
    if len(eligible) < len(bonds):
        result.warnings.append("Неподходящие по профилю, неизвестные рейтинги, сложные денежные потоки и неликвидные выпуски исключены из покупок.")

    def score(b: BondSnapshot) -> tuple:
        premium = (b.yield_pct - b.benchmark_yield_pct) if b.yield_pct is not None and b.benchmark_yield_pct is not None else None
        band = band_priority(b.rating, profile.min_rating, premium)
        # Compare credit spreads where a same-term benchmark exists; do not reward duration blindly.
        carry = b.yield_pct - (b.benchmark_yield_pct or 0) - news_penalty(b, signals, now, policy)
        # Known spreads and raw yields are different quantities: never compare
        # 2 pp of verified spread with 18% YTM as if they were the same score.
        return (band, b.instrument_id in held, b.benchmark_yield_pct is not None, carry, -b.spread_pct, b.instrument_id)

    corp = sorted((b for b in eligible if not b.government), key=score, reverse=True)
    gov = sorted((b for b in eligible if b.government), key=score, reverse=True)
    corp_target = max(ZERO, total - result.reserve_rub - gov_target)
    # Leave room for estimated costs so fees cannot immediately push an issuer over its hard limit.
    cap = max(ZERO, total - total * policy.cash_reserve_pct / 100) * D(str(profile.max_issuer_share_pct)) / 100
    desired = max(profile.min_issues - (1 if gov_target else 0), math.ceil(corp_target / cap) if cap else 0)
    representatives: dict[str, BondSnapshot] = {}
    ladder_counts = [0, 0, 0]
    horizon_days = max(1, round(profile.horizon_months * 365.25 / 12))
    while corp and len(representatives) < desired:
        best_band = score(corp[0])[0]
        same_band = [b for b in corp if score(b)[0] == best_band]
        bucket = lambda b: min(2, (b.maturity - now.date()).days * 3 // horizon_days)
        pick = min(same_band, key=lambda b: (ladder_counts[bucket(b)], -int(b.instrument_id in held),
                                            -int(score(b)[2]), -score(b)[3], b.instrument_id))
        representatives[pick.issuer] = pick
        ladder_counts[bucket(pick)] += 1
        corp = [b for b in corp if b.issuer != pick.issuer]
    if representatives:
        weight = min(cap, corp_target / len(representatives))
        result.targets.update({issuer: weight for issuer in representatives})
    if gov_target and gov:
        representatives[gov[0].issuer] = gov[0]
        result.targets[gov[0].issuer] = gov_target
    elif gov_target:
        result.warnings.append("Нет проверенной ОФЗ под горизонт профиля; её целевую долю оставляем в деньгах.")
    if len(representatives) < profile.min_issues:
        result.warnings.append(f"Цель — не менее {profile.min_issues} выпусков; проверенных направлений сейчас {len(representatives)}. Лимиты не ослаблены.")
    unallocated = max(ZERO, total - result.reserve_rub - sum(result.targets.values(), ZERO))
    # What companies cannot take within their limit goes to OFZ, up to the profile's OFZ ceiling,
    # exactly as in the portfolio builder. With OFZ banned it stays in cash.
    if unallocated > policy.min_trade_rub and gov and profile.max_gov_share_pct > 0:
        current = result.targets.get(gov[0].issuer, ZERO)
        extra = min(unallocated, max(ZERO, gov_ceiling - current))
        if extra > 0:
            representatives[gov[0].issuer] = gov[0]
            result.targets[gov[0].issuer] = current + extra
            unallocated -= extra
    if unallocated > policy.min_trade_rub:
        result.warnings.append(f"{money(unallocated)} целевой суммы остаётся без распределения: не хватает подходящих выпусков в пределах лимитов.")
    result.notes.append("Равные доли компаний в пределах лимита профиля; сроки распределяются по трём частям горизонта. ОФЗ — по заданной доле.")

    def drift(target: Decimal) -> Decimal:
        return max(total * policy.drift_pp / 100, target * policy.drift_relative)

    gaps = []
    for issuer, target in result.targets.items():
        is_gov = representatives[issuer].government
        gap = target - (gov_value if is_gov else values.get(issuer, ZERO))
        if gap >= drift(target) or (is_gov and gap > 0):
            gaps.append((issuer, gap))

    # Allocate the OFZ minimum first. Combine budgets before rounding to lots or using the book.
    budgets: dict[str, Decimal] = {}
    topups = []
    floor_budget = min(available, max(ZERO, gov_target - gov_value))
    for issuer, gap in gaps:
        if representatives[issuer].government and floor_budget > 0:
            budgets[issuer] = floor_budget
            available -= floor_budget
            gap -= floor_budget
        if gap > 0:
            topups.append((issuer, gap))
    gap_total = sum((gap for _, gap in topups), ZERO)
    cash_budget = min(available, gap_total)
    for issuer, gap in topups:
        budgets[issuer] = budgets.get(issuer, ZERO) + cash_budget * gap / gap_total
    for issuer, budget in budgets.items():
        b = representatives[issuer]
        lots = int(budget / (b.unit("buy") * b.lot * (1 + (policy.fee_pct + policy.slippage_pct) / 100)))
        reason = ("Восстановить минимальную долю ОФЗ по профилю" if floor_budget and b.government
                  else "Пополнить недостающую долю из свободных денег")
        a = action(b, "buy", lots, reason)
        if a:
            result.actions.append(a)
    if result.actions:
        result.stage = "cash"
        result.notes.append("Этот этап использует только свободные деньги. Продажи для финансирования покупок не требуются.")
        return result

    # If cash cannot restore an explicit OFZ floor, release only the shortfall.
    # These are risk-reduction sales, not a yield-chasing rotation.
    gov_missing = max(ZERO, gov_target - gov_value - max(ZERO, account.cash - result.reserve_rub))
    if gov_missing > 0 and gov and gov_missing >= gov[0].unit("buy") * gov[0].lot:
        for h in sorted(account.holdings, key=lambda h: (-h.value, h.instrument_id)):
            if h in gov_holdings or gov_missing <= 0:
                continue
            b = by_id.get(h.instrument_id)
            if not b or not executable(b, now, policy):
                continue
            lots = min(h.lots, math.ceil(gov_missing / (b.unit("sell") * b.lot)))
            a = action(b, "sell", lots, "Освободить деньги для обязательной доли ОФЗ", mandatory=True)
            if a:
                result.actions.append(a)
                gov_missing -= D(str(a.amount_rub)) * (1 - policy.fee_pct / 100)
        result.stage = "risk"
        result.notes.append("Сначала продажи для восстановления доли ОФЗ. Покупка ОФЗ — после исполнения и обновления денег.")
        return result

    # Optional rotations: no trade for small drift, noisy yields, unmatched maturities or an uneconomic switch.
    # The profile's minimum benefit applies to the whole plan, not independently
    # to each small issuer position. Each leg must still cover its own costs.
    gain_total, switch_cost = ZERO, ZERO
    replacement_room = dict(gaps)
    possible = []
    for h in account.holdings:
        b = by_id.get(h.instrument_id)
        if not b or sane_yield(b.yield_pct) is None or not b.simple_cashflows:
            continue
        target = result.targets.get(b.issuer, ZERO)
        excess = values.get(b.issuer, ZERO) - target
        if excess <= drift(target):
            continue
        replacements = [representatives[issuer] for issuer, gap in gaps
                        if issuer != b.issuer and abs((representatives[issuer].maturity - b.maturity).days) <= 365]
        if not replacements:
            continue
        replacement = max(replacements, key=lambda x: x.yield_pct)
        if not executable(b, now, policy):
            result.warnings.append(f"{b.name}: ротация отложена до свежих котировок и проверки ликвидности.")
            continue
        possible.append((replacement.yield_pct - b.yield_pct, h, b, replacement))
    for _, h, b, replacement in sorted(possible, key=lambda item: (-item[0], item[1].instrument_id)):
        replacements = [candidate for issuer, candidate in representatives.items()
                        if issuer != b.issuer and replacement_room.get(issuer, ZERO) >= candidate.unit("buy") * candidate.lot
                        and abs((candidate.maturity - b.maturity).days) <= 365]
        if not replacements:
            continue
        replacement = max(replacements, key=lambda x: x.yield_pct)
        target = result.targets.get(b.issuer, ZERO)
        excess = values.get(b.issuer, ZERO) - target
        lots = min(h.lots, int(max(ZERO, excess - drift(target) / 2) / (b.unit("sell") * b.lot)),
                   int(turnover_left / (b.unit("sell") * b.lot)), b.bid_lots,
                   int(replacement_room[replacement.issuer] / (b.unit("sell") * b.lot)),
                   int(b.daily_volume_lots * D(str(profile.liquidity_limit_pct_of_daily_turnover)) / 100))
        amount = b.unit("sell") * b.lot * lots
        years = min(1.0, profile.horizon_months / 12, max(0, (min(b.maturity, replacement.maturity) - now.date()).days / 365.25))
        gain = amount * D(str(max(0, replacement.yield_pct - b.yield_pct))) / 100 * D(str(years))
        cost = amount * (2 * (policy.fee_pct + policy.slippage_pct) + (b.spread_pct + replacement.spread_pct) / 2) / 100
        if gain <= cost * 2:
            continue
        a = action(b, "sell", lots, "Отклонение от цели и расчётная разница доходностей покрывают оценку издержек")
        if a:
            result.actions.append(a)
            values[b.issuer] -= D(str(a.amount_rub))
            replacement_room[replacement.issuer] -= D(str(a.amount_rub))
            gain_total += gain
            switch_cost += cost
    if result.actions and gain_total < switch_cost * 2 + D(str(profile.switch_threshold_rub)):
        result.actions.clear()
        result.estimated_cost_rub = ZERO
    if result.actions:
        result.stage = "rotation"
        result.notes.append("Ротация ограничена 20% счёта за этап. После исполнения продаж нужен новый план покупок; расчётная разница доходностей не равна прибыли.")
    else:
        result.notes.append("Сделки не подготовлены: отклонения, доступные лоты или расчётная выгода не проходят пороги стратегии.")
    return result
