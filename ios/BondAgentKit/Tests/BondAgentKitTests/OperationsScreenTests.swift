import XCTest
@testable import BondAgentKit

/// Экран «Операции»: заголовки строк, результат продажи, дни и фильтры — как в Т‑Инвестициях.
final class OperationsScreenTests: XCTestCase {
    private func deal(_ kind: String, _ name: String? = nil, type: String? = nil, qty: Int? = nil, lots: Int? = nil,
                      amount: Double = 0, category: String? = nil, icon: String? = nil, time: String? = nil,
                      result: Double? = nil, pct: Double? = nil) -> BDeal {
        BDeal(id: UUID().uuidString, time: time, kind: kind, name: name, icon: icon, quantity: qty, amount: amount,
              category: category, instrument_type: type, lots: lots, result_rub: result, result_pct: pct)
    }

    func testTradeTitlesUseGenitiveAfterTheCount() {
        XCTAssertEqual(operationTitle(deal("Покупка", "ВИС ФИНАНС БО-П13", type: "bond", qty: 1, category: "trade")),
                       "Покупка 1 облигации ВИС ФИНАНС БО-П13")
        XCTAssertEqual(operationTitle(deal("Продажа", "ОФЗ 26252", type: "bond", qty: 8, category: "trade")), "Продажа 8 облигаций ОФЗ 26252")
        XCTAssertEqual(operationTitle(deal("Продажа", "ХК Новотранс", type: "bond", qty: 3, category: "trade")), "Продажа 3 облигаций ХК Новотранс")
        XCTAssertEqual(operationTitle(deal("Покупка", "Мечел", type: "share", qty: 10, category: "trade")), "Покупка 10 акций Мечел")
        XCTAssertEqual(operationTitle(deal("Покупка", "Мечел", type: "share", qty: 21, category: "trade")), "Покупка 21 акции Мечел")
        XCTAssertEqual(operationTitle(deal("Покупка", "Мечел", type: "share", qty: 11, category: "trade")), "Покупка 11 акций Мечел")
        // У фонда считаем лоты, а не штуки.
        XCTAssertEqual(operationTitle(deal("Продажа", "Крупнейшие компании РФ", type: "etf", qty: 300, lots: 3, category: "trade")),
                       "Продажа 3 лотов фонда Крупнейшие компании РФ")
        XCTAssertEqual(operationTitle(deal("Покупка", "Т-Капитал ОФЗ", type: "etf", qty: 1, category: "trade")), "Покупка 1 лота фонда Т-Капитал ОФЗ")
    }

    func testMoneyFeeAndOldServerTitles() {
        XCTAssertEqual(operationTitle(deal("Пополнение", category: "money_in", icon: "money_in")), "Пополнение счета")
        XCTAssertEqual(operationTitle(deal("Вывод", category: "money_out", icon: "money_out")), "Вывод средств")
        XCTAssertEqual(operationTitle(deal("Комиссия за операцию", "ВИС ФИНАНС", category: "fee", icon: "fee")), "Комиссия за операцию")
        XCTAssertEqual(operationTitle(deal("Купон", "ОФЗ 26238", type: "bond", qty: 2, category: "income")), "Купон ОФЗ 26238")
        // Старый сервер не присылает ни раздел, ни вид бумаги: остаётся «Покупка НАЗВАНИЕ».
        XCTAssertEqual(operationTitle(deal("Покупка", "ОФЗ 26238", qty: 2)), "Покупка ОФЗ 26238")
        XCTAssertEqual(dealCategory(deal("Покупка", "ОФЗ 26238")), "trade")
        XCTAssertEqual(dealCategory(deal("Купон", "ОФЗ 26238")), "income")
        XCTAssertEqual(dealCategory(deal("Комиссия за операцию", "ОФЗ 26238")), "fee")
    }

    func testSaleResultLine() {
        XCTAssertEqual(operationResultText(deal("Продажа", "Мечел", amount: 372, result: -4, pct: 1.06)), "−4\u{00A0}₽ · 1,06%")
        XCTAssertEqual(operationResultText(deal("Продажа", "ОФЗ", amount: 871.92, result: -0.02, pct: 0)), "−0,02\u{00A0}₽ · 0%")
        XCTAssertEqual(operationResultText(deal("Продажа", "Фонд", amount: 18.93, result: 0.33, pct: 1.77)), "+0,33\u{00A0}₽ · 1,77%")
        XCTAssertNil(operationResultText(deal("Покупка", "Мечел", amount: -376)))
    }

    func testDayTitlesAndGrouping() {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Europe/Moscow")!
        let today = calendar.date(from: DateComponents(year: 2026, month: 11, day: 29, hour: 23))!
        func day(_ y: Int, _ m: Int, _ d: Int) -> Date { calendar.date(from: DateComponents(year: y, month: m, day: d))! }
        XCTAssertEqual(operationDayTitle(day(2026, 11, 29), today: today, calendar: calendar), "Сегодня")
        XCTAssertEqual(operationDayTitle(day(2026, 11, 28), today: today, calendar: calendar), "Вчера")
        XCTAssertEqual(operationDayTitle(day(2026, 11, 26), today: today, calendar: calendar), "26 ноября")
        XCTAssertEqual(operationDayTitle(day(2025, 12, 25), today: today, calendar: calendar), "25 декабря 2025")

        let days = operationDays([
            deal("Комиссия за операцию", time: "2026-11-28T10:00:01.5Z"), deal("Покупка", "ВИС", time: "2026-11-28T10:00:00Z"),
            deal("Продажа", "ОФЗ", time: "2026-11-26T09:00:00Z"), deal("Без времени"),
        ], calendar: calendar)
        XCTAssertEqual(days.map(\.deals.count), [2, 1])                       // строка без времени в список не попадает
        XCTAssertEqual(days.first?.deals.first?.kind, "Комиссия за операцию")   // порядок внутри дня — как прислал сервер
    }

    func testDetailRowsAndTitles() {
        let moscow = TimeZone(identifier: "Europe/Moscow")!
        XCTAssertEqual(OperationDetail.header("2026-11-28T19:11:00Z", timeZone: moscow), "28 ноября 2026 · 22:11")
        XCTAssertEqual(OperationDetail.tradeTime("2026-11-28T19:11:02.5Z", timeZone: moscow), "28 ноября · 22:11")
        XCTAssertEqual(OperationDetail.category("bond"), "ОБЛИГАЦИИ")
        XCTAssertEqual(OperationDetail.category("share"), "АКЦИИ")
        XCTAssertEqual(OperationDetail.category("etf"), "ФОНДЫ")
        XCTAssertNil(OperationDetail.category(nil))
        XCTAssertEqual([1, 2, 5, 21].map(OperationDetail.tradesTitle), ["1 сделка", "2 сделки", "5 сделок", "21 сделка"])

        var buy = deal("Покупка", "ВИС ФИНАНС БО-П13", type: "bond", qty: 1, amount: -969.92, category: "trade")
        buy.price = 966.3; buy.accrued_rub = 3.62; buy.fee_rub = 2.9
        XCTAssertEqual(OperationDetail.rows(buy).map(\.label), ["Количество", "Цена покупки", "НКД", "Комиссия"])
        XCTAssertEqual(OperationDetail.rows(buy).map(\.value), ["1 шт", "966,3\u{00A0}₽", "3,62\u{00A0}₽", "2,9\u{00A0}₽"])

        var sell = deal("Продажа", "Мечел", type: "share", qty: 10, amount: 372, category: "trade", result: -4, pct: 1.06)
        sell.price = 37.2; sell.fee_rub = 1.12
        let rows = OperationDetail.rows(sell)
        XCTAssertEqual(rows.map(\.label), ["Количество", "Цена продажи", "Комиссия", "Общий результат"])   // у акции НКД нет
        XCTAssertEqual(rows.last?.value, "−4\u{00A0}₽ · 1,06%")
        XCTAssertEqual(rows.last?.positive, false)
        XCTAssertEqual(rows.map(\.help), [nil, nil, .fee, .result])

        // У комиссии и пополнения строк нет: только шапка, сумма и счёт.
        XCTAssertTrue(OperationDetail.rows(deal("Комиссия за операцию", "ВИС", category: "fee", icon: "fee")).isEmpty)
        XCTAssertTrue(OperationDetail.rows(deal("Пополнение", category: "money_in", icon: "money_in")).isEmpty)
    }

    func testFiltersFollowReferenceRowsAndMatchCategories() {
        XCTAssertEqual(OperationFilter.rows.map { $0.map(\.rawValue) },
                       [["Все", "Сделки", "Комиссии", "Налоги", "Вармаржа"], ["Дивиденды и купоны", "Пополнения", "Выводы", "Другое"]])
        let fee = deal("Комиссия за операцию", category: "fee"), buy = deal("Покупка", "ОФЗ", category: "trade")
        XCTAssertTrue(OperationFilter.all.matches(fee) && OperationFilter.all.matches(buy))
        XCTAssertTrue(OperationFilter.fees.matches(fee) && !OperationFilter.fees.matches(buy))
        XCTAssertTrue(OperationFilter.trades.matches(buy) && !OperationFilter.trades.matches(fee))
    }
}
