import SwiftUI
import XCTest
@testable import BondAgentKit

final class ChatContextActionsTests: XCTestCase {
    func testPendingRebalanceSummarizesHistoricalActionsAndKeepsOutcomesSeparate() {
        var event = BAgentEvent(id: "one", title: "План ребалансировки", status: "new",
                                actions: [.init(side: "buy", amount_rub: 200.5)])
        XCTAssertEqual(event.rebalanceHighlights, ["Купить на \(rub2(200.5)) из свободных денег"])
        event.facts = [.init(label: "Цель", value: "Пополнить портфель")]
        event.total_sell_rub = 30
        XCTAssertEqual(event.rebalanceHighlights, ["Продать на \(rub2(30))", "Купить на \(rub2(200.5))", "Цель — Пополнить портфель"])
        event.status = "confirmed"
        XCTAssertTrue(event.rebalanceHighlights.isEmpty)
        event.status = "new"
        event.title = "План продажи облигаций"
        XCTAssertTrue(event.rebalanceHighlights.isEmpty)
    }

    func testPortfolioTableDisplaysRubleUnitOnce() throws {
        let layout = try XCTUnwrap(BondTableLayout(["Выпуск", "Стоимость", "После налога", "Погашение"]))
        let formatted = layout.values([.s("ОФЗ"), .s("1 067,63 ₽"), .s("15 ₽"), .s("2028-05-17")])
        XCTAssertEqual(formatted.top, "1 067,63 ₽")
        XCTAssertEqual(formatted.bottom, "купоны 15 ₽")
        let numeric = layout.values([.s("ОФЗ"), .n(1000), .n(15), .s("2028-05-17")])
        XCTAssertEqual(numeric.top, "1000\u{00A0}₽")
    }

    func testHoldingsTableReadsLikeTheHomeAssetRow() throws {
        let layout = try XCTUnwrap(BondTableLayout(["Выпуск", "Штук", "Цена за штуку, ₽", "Стоимость с НКД", "Доход, ₽", "Доход, %"]))
        let row = layout.values([.s("А101 БО-001Р-02"), .s("1"), .s("1001.70"), .s("1 009,15 ₽"), .s("-0.20"), .s("-0.02")])
        XCTAssertEqual(row.sub, "1 шт · " + rubT(1001.7))
        XCTAssertEqual(row.top, "1 009,15 ₽")
        XCTAssertEqual(row.bottom, gainBadge(-0.2, -0.02))
        // Дохода брокер не дал: подпись пустая, а не «0 ₽ · 0%».
        let unknown = layout.values([.s("ОФЗ 26238"), .s("2"), .s("952.90"), .s("1 919,02 ₽"), .s(""), .s("")])
        XCTAssertEqual(unknown.sub, "2 шт · " + rubT(952.9))
        XCTAssertEqual(unknown.bottom, "")
        // Обычная таблица расчёта по счёту строк актива не получает.
        XCTAssertNil(try XCTUnwrap(BondTableLayout(["Выпуск", "Стоимость", "После налога"])).gain)
    }

    func testCouponTableShowsPayoutDateAndPositionAmount() throws {
        let layout = try XCTUnwrap(BondTableLayout(["Выпуск", "Дата выплаты", "Штук", "Сумма, ₽"]))
        let row = layout.values([.s("Селигдар 001Р-03"), .s("20.12.2026"), .s("2"), .s("34.52")])
        XCTAssertEqual(row.name, "Селигдар 001Р-03")
        XCTAssertEqual(row.sub, "20.12.2026 · 2 шт")
        XCTAssertEqual(row.top, rubT(34.52))
        XCTAssertEqual(row.bottom, "")
        // Купон ещё не объявлен: прочерк, а не «0 ₽».
        let unknown = layout.values([.s("ГТЛК 002Р-07"), .s("11.01.2027"), .s("1"), .s("")])
        XCTAssertEqual(unknown.top, "—")
    }

    @MainActor
    func testPlanConfirmationSummarizesInsteadOfRepeatingTheList() {
        let event = BAgentEvent(id: "sale", title: "План продажи облигаций", status: "new",
                                actions: (0..<12).map { _ in .init(side: "sell", amount_rub: 1000) }, total_sell_rub: 11802.92)
        let rows = ChatRebalanceCard.confirmRows(event, account: "Брокерский счет")
        XCTAssertEqual(rows.map(\.0), ["Заявок", "Сумма продажи", "Счёт"])
        XCTAssertEqual(rows.map(\.1), ["12", rub(11802.92), "Брокерский счет"])
    }

    @MainActor
    func testLongListsFoldToThreeRows() {
        XCTAssertFalse(FoldedRows<Int, EmptyView>.folds(3))
        XCTAssertTrue(FoldedRows<Int, EmptyView>.folds(4))
        // Список с заявкой, которая не прошла, показываем целиком: предел равен числу строк.
        XCTAssertFalse(FoldedRows<Int, EmptyView>.folds(10, limit: 10))
    }

    func testSellAllFollowUpOffersConcreteActions() {
        let messages = [
            ChatMsg(me: false, text: "Скажите, что продавать: всё или конкретные выпуски."),
            ChatMsg(me: true, text: "Все"),
            ChatMsg(me: false, text: "Соберу котировки по всем выпускам и покажу заявки до подтверждения."),
        ]

        XCTAssertEqual(
            chatContextActions(messages),
            [
                ChatContextAction(title: "Показать котировки", prompt: "Покажи текущие котировки по всем выпускам перед продажей"),
                ChatContextAction(
                    title: "Подготовить продажу",
                    prompt: "Подготовь лимитные заявки на продажу всех облигаций из моего портфеля по текущим ценам спроса. Перед отправкой покажи параметры каждой заявки"
                ),
            ]
        )
    }

    func testQuestionAboutSaleScopeOffersChoice() {
        let messages = [ChatMsg(me: false, text: "Скажите, что продавать: всё или конкретные выпуски.")]

        XCTAssertEqual(chatContextActions(messages).map(\.title), ["Продать всё", "Выбрать выпуски"])
    }

    func testFailedQuoteRequestOffersRetryInsteadOfGenericMenu() {
        let messages = [
            ChatMsg(me: true, text: "Продай весь портфель"),
            ChatMsg(me: false, text: "Котировки получить не удалось — сервер вернул ошибку."),
        ]

        XCTAssertEqual(chatContextActions(messages).map(\.title), ["Повторить котировки", "Пока не готовить"])
    }

    func testUngroundedProviderFailureGuardStillOffersSaleRetry() {
        let messages = [
            ChatMsg(me: true, text: "Продай весь портфель"),
            ChatMsg(me: false, text: "Я ещё не проверил источник данных. Повторите запрос."),
        ]

        XCTAssertEqual(chatContextActions(messages).map(\.title), ["Повторить котировки", "Пока не готовить"])
    }

    func testUnrelatedAnswerKeepsDefaultMenu() {
        XCTAssertTrue(chatContextActions([ChatMsg(me: false, text: "Купон выплачивается раз в квартал.")]).isEmpty)
    }
}
