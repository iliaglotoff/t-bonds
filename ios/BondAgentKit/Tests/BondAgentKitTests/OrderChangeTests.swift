import XCTest
@testable import BondAgentKit

/// Форма изменения заявки: проверка ввода, шаг цены и сумма.
final class OrderChangeTests: XCTestCase {
    private let bond = BOrderChangeForm(order_id: "o", instrument: "ОФЗ 26238", direction: "ORDER_DIRECTION_BUY", lots: 2, lot_size: 1,
                                        price: "95.5", price_type: "PRICE_TYPE_POINT", price_unit: "% номинала", price_step: "0.01", nominal_rub: 1000)
    private let share = BOrderChangeForm(order_id: "s", instrument: "Мечел ап", direction: "ORDER_DIRECTION_BUY", lots: 1, lot_size: 10,
                                         price: "32", price_type: "PRICE_TYPE_CURRENCY", price_unit: "₽", price_step: "0.05")

    func testNothingToSendUntilSomethingChanges() {
        XCTAssertEqual(OrderChange.problem(bond, lots: 2, price: "95,5"), .unchanged)
        XCTAssertEqual(OrderChange.problem(bond, lots: 2, price: "95,50"), .unchanged)   // та же цена, записанная иначе
        XCTAssertNil(OrderChange.problem(bond, lots: 3, price: "95,5"))
        XCTAssertNil(OrderChange.problem(bond, lots: 2, price: "95,51"))
    }

    func testInvalidInputIsNamed() {
        XCTAssertEqual(OrderChange.problem(bond, lots: 0, price: "95,5"), .lots)
        XCTAssertEqual(OrderChange.problem(bond, lots: 2, price: ""), .price)
        XCTAssertEqual(OrderChange.problem(bond, lots: 2, price: "0"), .price)
        XCTAssertEqual(OrderChange.problem(bond, lots: 2, price: "abc"), .price)
        XCTAssertEqual(OrderChange.problem(bond, lots: 2, price: "95,555"), .step("0,01"))
        XCTAssertEqual(OrderChange.problem(share, lots: 1, price: "32,02"), .step("0,05"))
        XCTAssertNil(OrderChange.problem(share, lots: 1, price: "32,05"))
        XCTAssertNil(OrderChange.Problem.unchanged.text)   // кнопка недоступна без сообщения
    }

    func testPriceStepsStayOnTheGrid() {
        XCTAssertEqual(OrderChange.stepped(bond, price: "95,5", up: true), "95,51")
        XCTAssertEqual(OrderChange.stepped(bond, price: "95,5", up: false), "95,49")
        XCTAssertEqual(OrderChange.stepped(share, price: "32", up: true), "32,05")
        XCTAssertEqual(OrderChange.stepped(share, price: "0,05", up: false), "0,05")   // ниже одного шага не опускается
        XCTAssertEqual(OrderChange.stepped(bond, price: "", up: true), "95,51")       // пустое поле — от цены заявки
    }

    func testMarketHintsForTheTicket() {
        var vtb = share
        vtb.last_price = "40"; vtb.buy_money_rub = 4085
        XCTAssertEqual(OrderChange.lastRub(vtb), 40)
        XCTAssertEqual(OrderChange.changePct(vtb, price: "32")!, -20, accuracy: 0.0001)   // 32 ₽ против 40 ₽ на рынке
        XCTAssertNil(OrderChange.changePct(share, price: "32"))                           // рынка нет — строки нет
        // Свободные 4085 ₽ и 320 ₽ самой заявки: по 32 ₽ хватит на 13 лотов по 10 штук.
        XCTAssertEqual(OrderChange.available(vtb, price: "32"), 130)
        XCTAssertEqual(OrderChange.available(vtb, price: "44,05"), 100)
        XCTAssertNil(OrderChange.available(share, price: "32"))

        var ofz = bond
        ofz.last_price = "95.62"
        XCTAssertEqual(OrderChange.lastRub(ofz)!, 956.2, accuracy: 0.0001)                // проценты номинала в рубли
        XCTAssertEqual(OrderChange.suffix(ofz), "%")
        XCTAssertEqual(OrderChange.suffix(share), "₽")

        var selling = share
        selling.direction = "ORDER_DIRECTION_SELL"; selling.sell_max_lots = 4
        XCTAssertEqual(OrderChange.available(selling, price: "32"), 50)                   // 4 свободных лота и лот заявки
    }

    func testBondPriceInRublesAndBack() {
        XCTAssertTrue(OrderChange.hasRubles(bond))
        XCTAssertFalse(OrderChange.hasRubles(share))
        XCTAssertEqual(OrderChange.shown(bond, points: "80", rubles: true), "800")      // 80% от 1000 ₽
        XCTAssertEqual(OrderChange.shown(bond, points: "95.5", rubles: false), "95,5")
        XCTAssertEqual(OrderChange.points(bond, shown: "800", rubles: true), "80")
        XCTAssertEqual(OrderChange.points(bond, shown: "966,3", rubles: true), "96,63")
        XCTAssertEqual(OrderChange.points(share, shown: "32", rubles: true), "32")      // у акции цена и так в рублях
        // Цена в рублях проверяется на той же сетке шагов, что и в процентах.
        XCTAssertNil(OrderChange.problem(bond, lots: 2, price: OrderChange.points(bond, shown: "966,3", rubles: true)))
        XCTAssertEqual(OrderChange.problem(bond, lots: 2, price: OrderChange.points(bond, shown: "966,33", rubles: true)), .step("0,01"))
    }

    func testOrderInfoTexts() {
        let stop = BActiveOrder(id: "s", instrument: "ВИС ФИНАНС БО-П13", mode: "Стоп-лимит", status: "STOP_ORDER_STATUS_ACTIVE", lots: "1",
                                executed: "0", price: "800", direction: "ORDER_DIRECTION_BUY", quantity: 1, kind: "stop", stop_price: "8000",
                                accrued_rub: 3.16, code: "RU000A10FJ16")
        XCTAssertEqual(OrderInfo.section(stop), "Отложенные")
        XCTAssertEqual(OrderInfo.title(stop), "Стоп-лимит. Ждем 8\u{00A0}000\u{00A0}₽")
        XCTAssertEqual(OrderInfo.text(stop, account: "Брокерский счет"),
                       "Если цена вырастет, выставим лимитную заявку на покупку 1 шт по 800\u{00A0}₽ на Брокерский счет")
        XCTAssertEqual(OrderInfo.total(stop), 803.16)      // сумма в карточке — с накопленным купоном
        XCTAssertEqual(OrderInfo.unitPrice(stop), 800)     // цена за штуку — без него
        XCTAssertEqual(OrderInfo.cancelled(stop), "Отменили стоп-лимит ВИС ФИНАНС БО-П13")
        XCTAssertTrue(stop.isActive)

        let limit = BActiveOrder(id: "l", instrument: "Мечел", mode: "Лимитная", status: "EXECUTION_REPORT_STATUS_NEW", lots: "1",
                                 executed: "0", price: "320", direction: "ORDER_DIRECTION_SELL", quantity: 10)
        XCTAssertEqual(OrderInfo.section(limit), "Лимитные")
        XCTAssertEqual(OrderInfo.title(limit), "Лимитная заявка. Ждем 32\u{00A0}₽")
        XCTAssertEqual(OrderInfo.text(limit, account: "Брокерский счет"), "Продадим 10 шт по 32\u{00A0}₽ на Брокерский счет, когда на бирже появится такая цена")
        XCTAssertEqual(OrderInfo.cancelled(limit), "Отменили заявку Мечел")
    }

    func testStopOrderDirections() {
        func order(_ mode: String, sell: Bool, stop: Bool = true) -> BActiveOrder {
            BActiveOrder(id: "o", instrument: "Мечел", mode: mode, status: "N", lots: "1", executed: "0", price: "320",
                         direction: sell ? "ORDER_DIRECTION_SELL" : "ORDER_DIRECTION_BUY", quantity: 10, kind: stop ? "stop" : nil, stop_price: "38")
        }
        func text(_ mode: String, sell: Bool) -> String { OrderInfo.text(order(mode, sell: sell), account: "счет") }
        XCTAssertTrue(text("Стоп-лимит", sell: false).hasPrefix("Если цена вырастет"))
        XCTAssertTrue(text("Стоп-лимит", sell: true).hasPrefix("Если цена упадет"))
        XCTAssertEqual(text("Стоп-маркет", sell: true), "Если цена упадет, продадим 10 шт по рыночной цене на счет")
        // Тейк-профит ждёт выгодной цены, а не убытка.
        XCTAssertEqual(text("Тейк-профит", sell: true), "Если цена вырастет, выставим заявку на продажу 10 шт на счет")
        XCTAssertEqual(text("Тейк-профит", sell: false), "Если цена упадет, выставим заявку на покупку 10 шт на счет")
        XCTAssertEqual(OrderInfo.chip(order("Тейк-профит", sell: true)), "TP")
        XCTAssertEqual(OrderInfo.chip(order("Стоп-маркет", sell: true)), "SL")
        XCTAssertTrue(OrderInfo.falling(order("Лимитная", sell: false, stop: false)))    // покупка ждёт снижения
        XCTAssertFalse(OrderInfo.falling(order("Лимитная", sell: true, stop: false)))
    }

    func testNameWrapsByWords() {
        XCTAssertEqual(OrderChange.wrappedLines("ВИС ФИНАНС БО-П13", perLine: 18), 1)                 // большой экран
        XCTAssertEqual(OrderChange.wrappedLines("ВИС ФИНАНС БО-П13", perLine: 14), 2)                 // iPhone SE
        XCTAssertEqual(OrderChange.wrappedLines("Мечел - Привилегированные акции", perLine: 18), 3)
        XCTAssertEqual(OrderChange.wrappedLines("", perLine: 18), 1)
    }

    func testAmountAndPriceText() {
        XCTAssertEqual(OrderChange.amount(bond, lots: 2, price: "95,5"), 1910)      // 95,5% от 1000 ₽ × 2 шт
        XCTAssertEqual(OrderChange.amount(share, lots: 1, price: "32"), 320)        // 32 ₽ × 10 шт в лоте
        XCTAssertNil(OrderChange.amount(share, lots: 1, price: ""))
        XCTAssertEqual(OrderChange.priceText(bond, price: "95,5"), "95,5% номинала")
        XCTAssertEqual(OrderChange.priceText(share, price: "32,05"), "32,05\u{00A0}₽")
    }
}
