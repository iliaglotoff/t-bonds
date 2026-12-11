import XCTest
@testable import BondAgentKit

/// Найдено на финальных тестах 3 декабря 2026: «сейчас» у вчерашнего сообщения, «Сегодня» над вчерашним чатом,
/// «1:16 PM» у приветствия, «₽» на отдельной строке и просьба «Нажмите «Подтвердить покупку»» под отправленной корзиной.
final class ChatDatesTests: XCTestCase {
    private var calendar: Calendar = {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = TimeZone(identifier: "Europe/Moscow")!
        return c
    }()
    private func date(_ day: Int, _ hour: Int, _ minute: Int = 0) -> Date {
        calendar.date(from: DateComponents(year: 2026, month: 12, day: day, hour: hour, minute: minute))!
    }
    private func msg(_ at: Date?, me: Bool = false) -> ChatMsg { ChatMsg(me: me, text: "x", at: at) }

    func testTwelveHourTimeFromOldSnapshotsIsShownInTwentyFourHours() {
        XCTAssertEqual(ChatMsg.displayTime("1:16 PM"), "13:16")
        XCTAssertEqual(ChatMsg.displayTime("12:05 AM"), "00:05")
        XCTAssertEqual(ChatMsg.displayTime("12:30 PM"), "12:30")
        XCTAssertEqual(ChatMsg.displayTime("22:01"), "22:01")
    }

    func testChatListShowsTimeYesterdayOrDateInsteadOfNow() {
        let now = date(3, 10)
        XCTAssertEqual(ChatMsg.listDate(msg(date(3, 9, 59)), now: now, calendar: calendar).count, 5)
        XCTAssertEqual(ChatMsg.listDate(msg(date(2, 22, 1)), now: now, calendar: calendar), "вчера")
        XCTAssertNotEqual(ChatMsg.listDate(msg(date(1, 12)), now: now, calendar: calendar), "сейчас")
        var old = ChatMsg(me: false, text: "x", time: "1:16 PM")
        old.at = nil
        XCTAssertEqual(ChatMsg.listDate(old, now: now, calendar: calendar), "13:16")
    }

    func testDaySeparatorsFollowMessageDates() {
        let now = date(3, 10)
        XCTAssertEqual(ChatDays.opening(msg(date(2, 22)), now: now, calendar: calendar), "Вчера")
        XCTAssertEqual(ChatDays.opening(nil, now: now, calendar: calendar), "Сегодня")
        XCTAssertNil(ChatDays.opening(msg(nil), now: now, calendar: calendar))
        XCTAssertNil(ChatDays.title(before: msg(date(2, 21)), msg(date(2, 22)), now: now, calendar: calendar))
        XCTAssertEqual(ChatDays.title(before: msg(date(2, 22)), msg(date(3, 9)), now: now, calendar: calendar), "Сегодня")
        XCTAssertEqual(ChatDays.title(before: msg(nil), msg(date(3, 9)), now: now, calendar: calendar), "Сегодня")
        XCTAssertNil(ChatDays.title(before: msg(date(3, 9)), msg(nil), now: now, calendar: calendar))
    }

    func testRoubleSignStaysWithTheNumber() {
        let nb = "\u{00A0}"
        XCTAssertEqual(ChatText.shown("На счёте свободно 1 597 ₽.", decided: false), "На счёте свободно 1\(nb)597\(nb)₽.")
        XCTAssertEqual(ChatText.shown("4 выпуска не купить", decided: false), "4 выпуска не купить")
        XCTAssertEqual(ChatText.shown("доходность 15,2 %", decided: false), "доходность 15,2\(nb)%")
    }

    func testConfirmPromptDisappearsOnceTheCardIsDecided() {
        let text = "Готово к покупке: ОФЗ 26242 — 1 шт на 899 ₽. Нажмите «Подтвердить покупку»."
        XCTAssertTrue(ChatText.shown(text, decided: false).contains("Нажмите"))
        XCTAssertEqual(ChatText.shown(text, decided: true), "Готово к покупке: ОФЗ 26242 — 1 шт на 899\u{00A0}₽.")
        XCTAssertFalse(ChatText.shown("Заявка готова. Нажмите «Подтвердить» в карточке, чтобы отправить заявку.", decided: true)
            .contains("Нажмите"))
    }

    @MainActor
    func testBasketFromTheOtherModeIsLabelled() {
        XCTAssertEqual(BasketCard.otherMode("sandbox", current: "production"), "Песочница")
        XCTAssertEqual(BasketCard.otherMode("production", current: "sandbox"), "Реальный счёт")
        XCTAssertNil(BasketCard.otherMode("sandbox", current: "sandbox"))
        XCTAssertNil(BasketCard.otherMode(nil, current: "production"))
    }

    @MainActor
    func testRetryButtonCountsOnlyFailedOrders() {
        func legs(_ statuses: [String]) -> [BBasket.Leg] { statuses.map { BBasket.Leg(status: $0) } }
        XCTAssertNil(BasketCard.retryTitle(legs(["submitted", "submitted"])))
        XCTAssertEqual(BasketCard.retryTitle(legs(["submitted", "failed"])), "Повторить заявку")
        XCTAssertEqual(BasketCard.retryTitle(legs(["failed", "failed", "submitted"])), "Повторить 2 заявки")
        XCTAssertEqual(BasketCard.retryTitle(legs(Array(repeating: "failed", count: 5))), "Повторить 5 заявок")
        XCTAssertEqual(BasketCard.retryTitle(legs(Array(repeating: "failed", count: 12))), "Повторить 12 заявок")
    }
}
