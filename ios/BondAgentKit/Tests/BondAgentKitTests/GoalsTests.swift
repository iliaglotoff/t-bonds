import XCTest
@testable import BondAgentKit

final class GoalsTests: XCTestCase {
    private func goal(_ share: Double = 50) -> InvestGoal {
        InvestGoal(kind: .flat, title: "Квартира", target: 1_000_000, deadline: Date(), monthly: 10_000, sharePct: share)
    }

    func testSavedIsShareOfRealAccountValue() {
        XCTAssertEqual(goalSaved(goal(), total: 400_000), 200_000)
        XCTAssertEqual(goalSaved(goal(), total: -5), 0)
        XCTAssertEqual(goalProgress(saved: 2_000_000, target: 1_000_000), 1)
    }

    func testStagesOpenAtEachQuarter() {
        XCTAssertEqual(goalStageIndex(progress: 0.249), 0)
        XCTAssertEqual(goalStageIndex(progress: 0.25), 1)
        XCTAssertEqual(goalStageIndex(progress: 0.75), 3)
        XCTAssertEqual(goalStageIndex(progress: 1), 4)
        XCTAssertEqual(goalStageAmount(target: 1_000_000, index: 1), 500_000)
        XCTAssertTrue(GoalKind.allCases.allSatisfy { $0.stages.count == 4 })
    }

    func testForecastWithoutIncomeIsSimpleDivision() {
        XCTAssertEqual(goalMonthsToReach(saved: 100, target: 1_000, monthly: 100, annualPct: 0), 9)
        XCTAssertEqual(goalMonthsToReach(saved: 1_000, target: 1_000, monthly: 0, annualPct: 15), 0)
        XCTAssertNil(goalMonthsToReach(saved: 0, target: 1_000, monthly: 0, annualPct: 0))
        XCTAssertEqual(goalMonthlyNeeded(saved: 100, target: 1_000, months: 9, annualPct: 0), 100)
    }

    func testNeededMonthlyReachesTargetWithIncome() throws {
        let need = goalMonthlyNeeded(saved: 100_000, target: 1_000_000, months: 60, annualPct: 15)
        XCTAssertEqual(try XCTUnwrap(goalMonthsToReach(saved: 100_000, target: 1_000_000, monthly: need + 1, annualPct: 15)), 60)
        XCTAssertEqual(goalMonthlyNeeded(saved: 900_000, target: 1_000_000, months: 60, annualPct: 15), 0)
    }

    @MainActor func testReadyIllustrationsAreInTheBundleAndKeepTheTileProportion() throws {
        for kind in GoalKind.allCases {
            let image = try XCTUnwrap(GoalImages.image(kind), "\(kind.rawValue)")
            XCTAssertEqual(image.size.width / image.size.height, GoalImages.aspect, accuracy: 0.01)
        }
    }

    func testEveryKindHasAOneLineSubtitleWithoutAColon() {
        for kind in GoalKind.allCases {
            XCTAssertFalse(kind.subtitle.isEmpty)
            XCTAssertFalse(kind.subtitle.contains(":"))
            XCTAssertNotEqual(kind.subtitle, kind.stages.joined(separator: " · "))
        }
    }

    func testStatusSaysWhetherTheClientIsOnTime() {
        XCTAssertEqual(GoalStatus(forecast: nil, left: 12), GoalStatus(forecast: nil, left: 0))
        XCTAssertEqual(GoalStatus(forecast: nil, left: 12).value, "Нужен взнос побольше")
        XCTAssertFalse(GoalStatus(forecast: nil, left: 12).good)
        XCTAssertEqual(GoalStatus(forecast: 0, left: 12).value, "Достигнута")
        let early = GoalStatus(forecast: 46, left: 60)
        XCTAssertEqual([early.label, early.value], ["Успеваете раньше", "на 1 год 2 месяца"])
        XCTAssertTrue(early.good)
        let late = GoalStatus(forecast: 66, left: 60)
        XCTAssertEqual([late.label, late.value], ["Отстаёте", "на 6 месяцев"])
        XCTAssertFalse(late.good)
        XCTAssertEqual(GoalStatus(forecast: 60, left: 60).value, "Успеваете")
        XCTAssertNotEqual(GoalStatus(forecast: 60, left: 60).label, "Прогноз")   // «Прогноз» — строка плана с датой
    }

    func testSuggestedPaymentIsTheMinimumRoundedUpTo500AndReachesTheGoalInTime() throws {
        XCTAssertEqual(goalMonthlySuggested(saved: 100, target: 1_000, months: 9, annualPct: 0), 500)
        XCTAssertEqual(goalMonthlySuggested(saved: 0, target: 600_000, months: 36, annualPct: 0), 17_000)
        XCTAssertEqual(goalMonthlySuggested(saved: 2_000, target: 1_000, months: 12, annualPct: 0), 0)   // уже накоплено
        let payment = goalMonthlySuggested(saved: 10_000, target: 2_000_000, months: 36, annualPct: 16.9)
        XCTAssertLessThanOrEqual(try XCTUnwrap(goalMonthsToReach(saved: 10_000, target: 2_000_000, monthly: payment, annualPct: 16.9)), 36)
    }

    func testTermOfASavedGoalDoesNotLoseAMonthWhenItIsOpenedAgain() throws {
        let calendar = Calendar(identifier: .gregorian)
        let saved = Date(timeIntervalSince1970: 1_796_000_000)
        let deadline = try XCTUnwrap(calendar.date(byAdding: .month, value: 84, to: saved))
        let minuteLater = saved.addingTimeInterval(60)
        XCTAssertEqual(goalMonthsBetween(minuteLater, deadline, calendar: calendar), 83)      // целых месяцев уже на один меньше
        XCTAssertEqual(goalTermMonths(minuteLater, deadline, calendar: calendar), 84)
        XCTAssertEqual(goalTermMonths(saved.addingTimeInterval(20 * 86_400), deadline, calendar: calendar), 83)   // прошло три недели
        // Цель с минимальным взносом сразу после сохранения идёт по сроку, а не отстаёт на месяц.
        let year = try XCTUnwrap(calendar.date(byAdding: .month, value: 12, to: saved))
        let payment = goalMonthlySuggested(saved: 0, target: 300_000, months: 12, annualPct: 0)
        let forecast = goalMonthsToReach(saved: 0, target: 300_000, monthly: payment, annualPct: 0)
        XCTAssertTrue(GoalStatus(forecast: forecast, left: goalTermMonths(minuteLater, year, calendar: calendar)).good)
    }

    // MARK: связи полей в форме цели

    private func plan() -> GoalPlan { GoalPlan(target: 3_000_000, months: 60, sharePct: 100, total: 10_000, annualPct: 0) }

    func testNewGoalOpensWithTheMinimumPaymentForItsTerm() {
        let p = plan()
        XCTAssertEqual(p.monthly, 50_000)                    // (3 000 000 − 10 000) / 60 = 49 833 → вверх до 500
        XCTAssertTrue(p.reachable)
        XCTAssertEqual(p.lead, .term)
    }

    func testTypingThePaymentMovesTheTerm() {
        var p = plan()
        p.setMonthly(100_000)
        XCTAssertEqual(p.months, 30)                         // 2 990 000 / 100 000 = 29,9 → 30 месяцев, не кратно полугоду
        XCTAssertEqual(p.monthly, 100_000)
        XCTAssertTrue(p.reachable)
        p.setMonthly(25_000)
        XCTAssertEqual(p.months, 120)
    }

    func testAPaymentTooSmallFor20YearsShowsItAndIsRaisedWhenTypingEnds() {
        var p = plan()
        p.setMonthly(1_485)                                  // так за 20 лет не накопить
        XCTAssertEqual(p.months, 240)
        XCTAssertFalse(p.reachable)
        p.finishMonthly()
        XCTAssertEqual(p.months, 240)
        XCTAssertEqual(p.monthly, 12_500)                    // 2 990 000 / 240 = 12 458 → 12 500
        XCTAssertTrue(p.reachable)
        var zero = plan()
        zero.setMonthly(0); zero.finishMonthly()
        XCTAssertEqual(zero.monthly, 12_500)
        var fine = plan()
        fine.setMonthly(100_000); fine.finishMonthly()
        XCTAssertEqual(fine.monthly, 100_000)                // достаточный взнос остаётся как введён
    }

    func testDraggingTheTermSnapsToHalfYearsAndRefillsThePayment() {
        var p = plan()
        p.setMonthly(100_000)                                // срок 30 месяцев
        p.setTerm(32.4)
        XCTAssertEqual(p.months, 30)
        p.setTerm(35)
        XCTAssertEqual(p.months, 36)
        XCTAssertEqual(p.monthly, 83_500)                    // 2 990 000 / 36 = 83 056 → 83 500
        p.setTerm(1)
        XCTAssertEqual(p.months, 6)                          // бегунком меньше полугода не поставить
        p.setTerm(500)
        XCTAssertEqual(p.months, 240)
    }

    func testAmountAndShareKeepTheTermAndRefillThePayment() {
        var p = plan()
        p.setMonthly(100_000)                                // срок 30 месяцев задан взносом
        p.setTarget(1_500_000)
        XCTAssertEqual(p.months, 30)
        XCTAssertEqual(p.monthly, 50_000)                    // 1 490 000 / 30 = 49 667 → 50 000
        p.setShare(0)
        XCTAssertEqual(p.saved, 0)
        XCTAssertEqual(p.months, 30)
        XCTAssertEqual(p.monthly, 50_000)                    // 1 500 000 / 30
        XCTAssertEqual(p.lead, .term)
    }

    func testAGoalAlreadySavedNeedsNoPayment() {
        var p = GoalPlan(target: 5_000, months: 12, sharePct: 100, total: 10_000, annualPct: 0)
        XCTAssertTrue(p.alreadySaved)
        XCTAssertEqual(p.monthly, 0)
        p.setMonthly(1_000)
        XCTAssertEqual(p.months, 1)                          // срок не бывает меньше месяца
        XCTAssertTrue(p.reachable)
    }

    func testYieldArrivingLaterUpdatesOnlyTheDerivedValue() {
        var byTerm = plan()
        byTerm.setYield(16.9)
        XCTAssertEqual(byTerm.months, 60)
        XCTAssertLessThan(byTerm.monthly, 50_000)            // с доходностью взнос меньше
        XCTAssertTrue(byTerm.reachable)
        var byPayment = plan()
        byPayment.setMonthly(25_000)                         // 120 месяцев без доходности
        byPayment.setYield(16.9)
        XCTAssertEqual(byPayment.monthly, 25_000)            // свой взнос клиента не трогаем
        XCTAssertLessThan(byPayment.months, 120)
        var saved = GoalPlan(target: 3_000_000, months: 60, monthly: 7_000, sharePct: 100, total: 10_000, annualPct: 0)
        saved.setYield(16.9)
        XCTAssertEqual([Double(saved.months), saved.monthly], [60, 7_000])   // сохранённую цель до правки не меняем
    }

    func testAnotherKindBringsItsOwnAmountAndTermOnlyWhereTheClientChangedNothing() {
        var p = plan()
        p.setDefaults(target: 300_000, months: 12)
        XCTAssertEqual([p.target, Double(p.months), p.monthly], [300_000, 12, 24_500])   // 290 000 / 12 = 24 167 → 24 500
        p.setDefaults(target: nil, months: 36)
        XCTAssertEqual([p.target, Double(p.months), p.monthly], [300_000, 36, 8_500])    // 290 000 / 36 = 8 056 → 8 500
    }

    func testTheGoalButtonInvestsFreeCashForTheGoalTermAndNeverThePaymentOrTheTarget() {
        // Цель на 3 000 000 ₽ со взносом 33 000 ₽; на счёте свободно 4 085,6 ₽.
        let action = GoalInvest(cash: 4_085.6, months: 48)
        XCTAssertEqual(action, .invest(amount: 4_085, request: "Собери портфель на \(rub(4_085)) на 4 года"))
        XCTAssertEqual(action.title, "Вложить \(rub(4_085))")
        XCTAssertEqual(GoalInvest.term(54), "54 месяца")      // неполные годы — месяцами, срок не обрезается до «4 года»
        XCTAssertEqual(GoalInvest.term(60), "5 лет")
        XCTAssertEqual(GoalInvest.term(0), "1 месяц")
        XCTAssertEqual(GoalInvest(cash: 999.9, months: 48), .topUp)   // покупать не на что
        XCTAssertEqual(GoalInvest(cash: 0, months: 48).title, "Пополнить счёт")
    }

    func testTermText() {
        XCTAssertEqual(goalTermText(8), "8 месяцев")
        XCTAssertEqual(goalTermText(30), "2 года 6 месяцев")
        XCTAssertEqual(goalTermText(60), "5 лет")
    }

    func testOldSnapshotWithoutGoalsStillDecodes() throws {
        struct Holder: Codable { var goals: [InvestGoal]? = nil }
        XCTAssertNil(try JSONDecoder().decode(Holder.self, from: Data("{}".utf8)).goals)
        let data = try JSONEncoder().encode(Holder(goals: [goal()]))
        XCTAssertEqual(try JSONDecoder().decode(Holder.self, from: data).goals?.first?.kind, .flat)
    }
}
