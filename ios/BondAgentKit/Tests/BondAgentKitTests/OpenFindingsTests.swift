import XCTest
@testable import BondAgentKit

/// Открытые находки ручных тестов в песочнице (03.12.2026).
final class OpenFindingsTests: XCTestCase {
    private func order(_ type: String, status: String = "pending", result: JSONValue? = nil) -> BOrder {
        BOrder(request_id: "r", account_id: "sandbox", instrument_id: "SU26238RMFS4_TQOB", instrument_name: "ОФЗ 26238",
               quantity: 1, direction: "ORDER_DIRECTION_BUY", price: type == "ORDER_TYPE_LIMIT" ? "50.5" : nil,
               order_type: type, rationale: "", status: status, confirmation_code: "", price_type: "PRICE_TYPE_POINT", result: result)
    }

    func testSignalForASoldBondIsNotUnderWatch() {
        let signal = BAgentEvent(id: "w", created_at: "2026-12-03T09:08:00Z", kind: "issuer_weekly_risk", title: "Сигнал",
                                 status: "info", instruments: [.init(name: "ЭнергоТехСервис 001P-09")], actions: [],
                                 total_sell_rub: 0, total_buy_rub: 0)
        XCTAssertEqual(MonitoringBoard([signal]).watch.map(\.id), ["w"])                       // портфель ещё не загружен
        XCTAssertEqual(MonitoringBoard([signal], held: ["ЭнергоТехСервис 001P-09"]).watch.map(\.id), ["w"])
        let sold = MonitoringBoard([signal], held: ["ОФЗ 26238"])
        XCTAssertTrue(sold.watch.isEmpty)
        XCTAssertEqual(sold.answer(papers: 1).big, "Рисков нет")
    }

    @MainActor
    func testConfirmSheetShowsTheBrokerTotal() {
        let estimate: JSONValue = .o(["orderPrice": .o(["totalOrderAmount": .o(["currency": .s("rub"), "units": .s("1023"), "nano": .n(450_000_000)])])])
        XCTAssertEqual(estimatedTotalRub(estimate) ?? 0, 1023.45, accuracy: 0.001)
        XCTAssertNil(estimatedTotalRub(.o(["orderBook": .o([:])])))
        XCTAssertEqual(OrderCard.reviewRows(order("ORDER_TYPE_MARKET"), total: 1023.45).last?.0, "Сумма, ориентир")
        XCTAssertEqual(OrderCard.reviewRows(order("ORDER_TYPE_LIMIT"), total: 1023.45).last?.0, "Сумма")
        XCTAssertEqual(OrderCard.reviewRows(order("ORDER_TYPE_LIMIT"), total: nil).count, 3)
    }

    func testOrderWithdrawnOnTheOrdersScreenIsNotShownAsActive() {
        XCTAssertTrue(order("ORDER_TYPE_LIMIT", status: "submitted", result: .o(["orderId": .s("x"), "withdrawn": .b(true)])).withdrawn)
        XCTAssertFalse(order("ORDER_TYPE_LIMIT", status: "submitted", result: .o(["orderId": .s("x")])).withdrawn)
    }
}

final class WriteSessionsTests: XCTestCase {
    func testIdleWritePoolIsReplacedButBusyPoolIsReused() {
        let pool = WriteSessions()
        let start = Date()
        let first = pool.current(now: start)
        XCTAssertTrue(pool.current(now: start.addingTimeInterval(10)) === first)
        pool.touch(now: start.addingTimeInterval(20))
        XCTAssertTrue(pool.current(now: start.addingTimeInterval(65)) === first)
        // nginx закрыл бы простаивающее соединение: после 50 с тишины пул новый.
        XCTAssertFalse(pool.current(now: start.addingTimeInterval(200)) === first)
    }
}

final class ActiveOrdersShortcutTests: XCTestCase {
    @MainActor
    func testChatShortcutOpensActiveOrdersTab() {
        // Кнопка «Активные заявки» из чата открывала экран на вкладке «Операции».
        let store = AppStore()
        store.restoringState = true
        XCTAssertFalse(store.ordersStartActive)
        store.openActiveOrders()
        XCTAssertTrue(store.ordersStartActive)
    }
}
