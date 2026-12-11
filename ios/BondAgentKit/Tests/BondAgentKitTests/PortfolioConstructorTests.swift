import XCTest
@testable import BondAgentKit

final class PortfolioConstructorTests: XCTestCase {
    private let range = PortfolioConstructor.YieldRange(min: 15.6, max: 18.9, profile: 18.4)

    func testTermSliderStepsFromAYearToTheProfileHorizon() {
        XCTAssertEqual(PortfolioConstructor.termStep(horizon: 24), 1)
        XCTAssertEqual(PortfolioConstructor.termStep(horizon: 36), 3)
        XCTAssertEqual(PortfolioConstructor.termStep(horizon: 84), 6)
        XCTAssertEqual(PortfolioConstructor.snapTerm(12, horizon: 84), 12)
        XCTAssertEqual(PortfolioConstructor.snapTerm(25.2, horizon: 84), 24)
        XCTAssertEqual(PortfolioConstructor.snapTerm(28, horizon: 84), 30)
        XCTAssertEqual(PortfolioConstructor.snapTerm(16.4, horizon: 36), 15)
        XCTAssertNil(PortfolioConstructor.snapTerm(84, horizon: 84))     // правый край — срок профиля целиком
        XCTAssertNil(PortfolioConstructor.snapTerm(81.5, horizon: 84))
        XCTAssertEqual(PortfolioConstructor.snapTerm(80, horizon: 84), 78)
        XCTAssertNil(PortfolioConstructor.snapTerm(39.5, horizon: 40))   // срок профиля не по шагу тоже достижим
    }

    func testTermDefaultsToTheProfileAndStaysInsideIt() {
        XCTAssertEqual(PortfolioConstructor.term(.init(), horizon: 36), 36)
        XCTAssertEqual(PortfolioConstructor.term(.init(termMonths: 12), horizon: 36), 12)
        XCTAssertEqual(PortfolioConstructor.term(.init(termMonths: 36), horizon: 24), 24)
        XCTAssertEqual(PortfolioConstructor.term(.init(termMonths: 12), horizon: 12), 12)
        XCTAssertFalse(PortfolioConstructor.hasTermChoice(horizon: 12))
        XCTAssertTrue(PortfolioConstructor.hasTermChoice(horizon: 18))
    }

    func testTermReadsAsYearsAndMonths() {
        XCTAssertEqual(PortfolioConstructor.termText(12), "1 год")
        XCTAssertEqual(PortfolioConstructor.termText(24), "2 года")
        XCTAssertEqual(PortfolioConstructor.termText(84), "7 лет")
        XCTAssertEqual(PortfolioConstructor.termText(18), "1,5 года")
        XCTAssertEqual(PortfolioConstructor.termText(15), "1 год 3 мес.")
        XCTAssertEqual(PortfolioConstructor.termText(33), "2 года 9 мес.")
    }

    func testYieldSliderStartsAtTheProfileAndSticksToIt() {
        XCTAssertEqual(PortfolioConstructor.yield(.init(), range), 18.4)
        XCTAssertEqual(PortfolioConstructor.yield(.init(targetYield: 17), range), 17)
        XCTAssertEqual(PortfolioConstructor.yield(.init(targetYield: 30), range), 18.9)   // цель вне диапазона нового срока
        XCTAssertEqual(PortfolioConstructor.yield(.init(targetYield: 10), range), 15.6)
        XCTAssertEqual(PortfolioConstructor.snapYield(17.04, range), 17.0)
        XCTAssertEqual(PortfolioConstructor.snapYield(99, range), 18.9)
        XCTAssertNil(PortfolioConstructor.snapYield(18.43, range))
    }

    func testRangeNeedsTheSameTermAndARealSpread() {
        let answer = BConstructorRange(horizon_months: 36, term_months: 24, yield_min_pct: 15.6, yield_max_pct: 18.9, yield_profile_pct: 18.4)
        XCTAssertEqual(PortfolioConstructor.range(answer, termMonths: 24), range)
        XCTAssertNil(PortfolioConstructor.range(answer, termMonths: 36))
        XCTAssertNil(PortfolioConstructor.range(nil, termMonths: 24))
        let flat = BConstructorRange(horizon_months: 36, term_months: 24, yield_min_pct: 16, yield_max_pct: 16.1, yield_profile_pct: 16)
        XCTAssertNil(PortfolioConstructor.range(flat, termMonths: 24))
        let empty = BConstructorRange(horizon_months: 36, term_months: 12, note: "На срок до 1 года подходящих облигаций сейчас нет.")
        XCTAssertNil(PortfolioConstructor.range(empty, termMonths: 12))
    }

    func testFlatAnswerShowsTheOnlyYieldInsteadOfADash() {
        // Счёт 9 985 ₽: лимит 499 ₽ на компанию отсёк все компании, остались ОФЗ — 14,0% без разброса.
        let flat = BConstructorRange(horizon_months: 12, term_months: 12, yield_min_pct: 14, yield_max_pct: 14, yield_profile_pct: 14)
        XCTAssertEqual(PortfolioConstructor.fixedYield(flat, termMonths: 12), 14)
        XCTAssertNil(PortfolioConstructor.fixedYield(flat, termMonths: 24))
        let spread = BConstructorRange(horizon_months: 36, term_months: 24, yield_min_pct: 15.6, yield_max_pct: 18.9, yield_profile_pct: 18.4)
        XCTAssertNil(PortfolioConstructor.fixedYield(spread, termMonths: 24))   // есть бегунок — числа отдельно нет
        let empty = BConstructorRange(horizon_months: 36, term_months: 12, note: "На срок до 1 года подходящих облигаций сейчас нет.")
        XCTAssertNil(PortfolioConstructor.fixedYield(empty, termMonths: 12))
        XCTAssertNil(PortfolioConstructor.fixedYield(nil, termMonths: 12))
    }

    func testRequestCarriesOnlyWhatDiffersFromTheProfile() {
        let plain = PortfolioConstructor.request(.init(), horizon: 36, range: range)
        XCTAssertNil(plain.termMonths)
        XCTAssertNil(plain.targetYield)
        let whole = PortfolioConstructor.request(.init(termMonths: 36, targetYield: 18.4), horizon: 36, range: range)
        XCTAssertNil(whole.termMonths)
        XCTAssertNil(whole.targetYield)
        let picked = PortfolioConstructor.request(.init(termMonths: 15, targetYield: 30), horizon: 36, range: range)
        XCTAssertEqual(picked.termMonths, 15)
        XCTAssertEqual(picked.targetYield, 18.9)   // цель уходит уже в пределах диапазона
        XCTAssertEqual(PortfolioConstructor.request(.init(targetYield: 17), horizon: 36, range: nil).targetYield, 17)
    }

    func testRangeRequestCarriesTheTermAndTheAmountWhenThereIsOne() {
        XCTAssertEqual(BackendClient.constructorPath(termMonths: 24, amount: nil), "/v1/portfolio/constructor?term_months=24")
        XCTAssertEqual(BackendClient.constructorPath(termMonths: 12, amount: 4085), "/v1/portfolio/constructor?term_months=12&amount_rub=4085")
    }

    func testRangeAnswerStaysFreshForFiveMinutes() {
        let now = Date()
        XCTAssertTrue(PortfolioConstructor.isFresh(now.addingTimeInterval(-60), now: now))
        XCTAssertFalse(PortfolioConstructor.isFresh(now.addingTimeInterval(-301), now: now))
        XCTAssertFalse(PortfolioConstructor.isFresh(nil, now: now))
        var d = Decl(); d.amount_rub = 0
        XCTAssertEqual(PortfolioConstructor.RangeKey(profile: d, months: 84, amount: 4085),
                       PortfolioConstructor.RangeKey(profile: d, months: 84, amount: 4085))
        XCTAssertNotEqual(PortfolioConstructor.RangeKey(profile: d, months: 84, amount: 4085),
                          PortfolioConstructor.RangeKey(profile: d, months: 24, amount: 4085))
    }

    func testBuildBodyLeavesOutUntouchedChoices() {
        XCTAssertEqual(BackendClient.buildBody(amount: 20_000) as NSDictionary, ["amount_rub": 20_000])
        XCTAssertEqual(BackendClient.buildBody(amount: 20_000, termMonths: 24, targetYield: 17.5) as NSDictionary,
                       ["amount_rub": 20_000, "term_months": 24, "target_yield_pct": 17.5])
    }
}

final class SheetSizeTests: XCTestCase {
    func testSheetsFollowTheirContent() {
        XCTAssertEqual(SheetSize.fitting(150), 180)      // короткое сообщение — не ниже минимума
        XCTAssertEqual(SheetSize.fitting(241), 250)      // измеренная шторка — шаг 10 pt
        XCTAssertLessThan(SheetSize.fitting(241) - 241, 10)
        XCTAssertEqual(SheetSize.fitting(2000), SheetSize.limit)
        // Подтверждение сделки считается по строкам и округляется с запасом на перенос текста.
        XCTAssertEqual(SheetSize.confirmation(rows: 5, limit: 900), 510)
        XCTAssertEqual(SheetSize.confirmation(rows: 3), 420)
    }
}
