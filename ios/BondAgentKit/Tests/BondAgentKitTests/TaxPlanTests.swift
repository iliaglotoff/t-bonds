import XCTest
@testable import BondAgentKit

/// Налог по своей ставке: до 2027 года — отдельная база, с 2027 — ступень шкалы, которую выбрал клиент.
final class TaxPlanTests: XCTestCase {
    private func summary() throws -> BTaxSummary {
        let json: [String: Any] = [
            "year": 2026, "withheld_rub": 0, "coupon_tax_paid_rub": 0, "coupons_received_rub": 0,
            "unrealized_gain_rub": 1000, "unrealized_tax_rub": 130, "rate_pct": 13, "high_rate_pct": 15,
            "threshold_rub": 2_400_000, "positions": [], "operations": [],
            "forecast_years": [["year": 2026, "coupons_rub": 1000], ["year": 2027, "coupons_rub": 3000]],
            "progressive_from_year": 2027, "agent_rate_pct": 13,
            "scale": [["from_rub": 0, "to_rub": 2_400_000, "rate_pct": 13], ["from_rub": 2_400_000, "to_rub": 5_000_000, "rate_pct": 15],
                      ["from_rub": 5_000_000, "to_rub": 20_000_000, "rate_pct": 18], ["from_rub": 20_000_000, "to_rub": 50_000_000, "rate_pct": 20],
                      ["from_rub": 50_000_000, "rate_pct": 22]],
        ]
        return try JSONDecoder().decode(BTaxSummary.self, from: JSONSerialization.data(withJSONObject: json))
    }

    func testTheBaseRateStaysForThisYearAndTheChosenStepAppliesFrom2027() throws {
        let d = try summary()
        let plan = try XCTUnwrap(TaxPlan(d, bracket: 1))              // зарплата больше 200 000 ₽ в месяц
        XCTAssertEqual(plan.rate(2026), 13)
        XCTAssertEqual(plan.rate(2027), 15)
        let split = plan.coupons(try XCTUnwrap(d.forecast_years))
        XCTAssertEqual(split.coupons, 4000)
        XCTAssertEqual(split.tax, 130 + 450)
        XCTAssertEqual(split.withheld, 520)                           // брокер удержит 13% со всего
        XCTAssertEqual(split.extra, 60)                               // остальное доначислит ФНС
        XCTAssertEqual(plan.sale(1000, year: 2027), 150)
        XCTAssertEqual(plan.sale(-500, year: 2027), 0)                // с убытка налога нет
    }

    func testTheLowestStepNeedsNoSurchargeAndAnOutOfRangeChoiceIsClamped() throws {
        let d = try summary()
        XCTAssertEqual(try XCTUnwrap(TaxPlan(d, bracket: 0)).coupons(try XCTUnwrap(d.forecast_years)).extra, 0)
        XCTAssertEqual(try XCTUnwrap(TaxPlan(d, bracket: 9)).clientRate, 22)
    }

    func testOldServerWithoutTheScaleKeepsTheFlatForecast() throws {
        let json: [String: Any] = ["year": 2026, "withheld_rub": 0, "coupon_tax_paid_rub": 0, "coupons_received_rub": 0,
                                   "unrealized_gain_rub": 0, "unrealized_tax_rub": 0, "rate_pct": 13, "high_rate_pct": 15,
                                   "threshold_rub": 2_400_000, "positions": [], "operations": []]
        let d = try JSONDecoder().decode(BTaxSummary.self, from: JSONSerialization.data(withJSONObject: json))
        XCTAssertNil(TaxPlan(d, bracket: 1))
    }

    func testTheYearResultAddsSalesAlreadyMadeAndTheHoldingsShareIgnoresTheirGain() {
        XCTAssertEqual(TaxPlan.yearResult(gain: 50.9, realized: -83.33), -32.43, accuracy: 0.001)   // убыток года — налога нет
        XCTAssertEqual(TaxPlan.yearResult(gain: 500, realized: -100), 400)
        XCTAssertEqual(TaxPlan.yearResult(gain: 500, realized: 310), 810)           // прибыль прошлых продаж тоже облагается
        XCTAssertEqual(TaxPlan.yearResult(gain: 500, realized: nil), 500)           // старый сервер
        XCTAssertEqual(TaxPlan.holdingsBase(gain: 50.9, realized: -83.33), 0)
        XCTAssertEqual(TaxPlan.holdingsBase(gain: 500, realized: -100), 400)
        XCTAssertEqual(TaxPlan.holdingsBase(gain: 500, realized: 310), 500)         // на бумаги на счёте — только их прибыль
        XCTAssertEqual(TaxPlan.holdingsBase(gain: -40, realized: nil), 0)
    }

    func testSaleTaxPerPaperIsItsShareOfTheTotalSoTheListAddsUpToTheCard() {
        func paper(_ name: String, _ gain: Double) -> BTaxPosition {
            BTaxPosition(name: name, quantity: 1, gain_rub: gain, gain_tax_rub: max(gain, 0) * 0.13)
        }
        let papers = [paper("А", 300), paper("Б", 100), paper("В", -50)]
        // Общий налог 26 ₽: прибыль 350 ₽ минус убыток продаж года 150 ₽, 13%.
        let rows = taxRows(papers, sale: true, saleTotal: 26)
        XCTAssertEqual(rows.map(\.position.name), ["А", "Б", "В"])
        XCTAssertEqual(rows.map(\.tax), [19.5, 6.5, 0])                          // 3/4 и 1/4 общего налога, с убытка — ничего
        XCTAssertEqual(rows.reduce(0) { $0 + $1.tax }, 26)
        XCTAssertEqual(taxRows(papers, sale: true, saleTotal: 0).map(\.tax), [0, 0, 0])   // убыток перекрыл всю прибыль
        XCTAssertEqual(taxRows(papers, sale: true).map(\.tax), [39, 13, 0])      // старый сервер: как прислал
    }

    func testBracketLabels() throws {
        let labels = try XCTUnwrap(try summary().scale).map { taxBracketLabel($0) }
        XCTAssertEqual(labels, ["до 2,4\u{00A0}млн", "2,4–5\u{00A0}млн", "5–20\u{00A0}млн", "20–50\u{00A0}млн", "от 50\u{00A0}млн"])
    }

    func testPaperCouponTaxUsesTheRateOfEachYear() throws {
        let plan = try XCTUnwrap(TaxPlan(try summary(), bracket: 2))
        let p = BTaxPosition(name: "А", quantity: 1, gain_rub: 0, gain_tax_rub: 0, coupons_rub: 300, coupon_tax_rub: 39,
                             coupons_by_year: [BTaxYearCoupons(year: 2026, coupons_rub: 100), BTaxYearCoupons(year: 2027, coupons_rub: 200)])
        XCTAssertEqual(taxRows([p], sale: false, plan: plan).first?.tax, 13 + 36)
        XCTAssertEqual(taxRows([p], sale: false).first?.tax, 39)      // без шкалы — как прислал сервер
    }
}
