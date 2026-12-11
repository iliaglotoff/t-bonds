import XCTest
@testable import BondAgentKit

final class ChatFollowUpsTests: XCTestCase {
    private func titles(_ messages: [ChatMsg], profile: Bool = true) -> [String] {
        chatFollowUps(messages, hasProfile: profile).map(\.title)
    }

    func testProfileSuggestionsChangeWithConversation() {
        let initial = profileChatSuggestions([])
        XCTAssertEqual(initial.count, 3)
        let history = [ChatMsg(me: true, text: initial[1].prompt), ChatMsg(me: false, text: "В этом месяце три выплаты.")]
        let next = profileChatSuggestions(history)
        XCTAssertEqual(Set(next.map(\.title)).count, 3)
        XCTAssertFalse(next.contains(initial[1]))
        XCTAssertTrue(next[1].prompt.contains("налог"))
        XCTAssertEqual(next, profileChatSuggestions(history + [ChatMsg(me: true, text: "Другой вопрос")]))
    }

    func testProfileSaleSuggestionKeepsDetailsInDraft() {
        let next = profileChatSuggestions([ChatMsg(me: true, text: "Хочу продать облигации"),
                                           ChatMsg(me: false, text: "Получил котировки")])
        XCTAssertEqual(next[0].title, "Подготовь продажу всех облигаций\nи покажи заявки до отправки")
        XCTAssertTrue(next[0].prompt.contains("Перед отправкой покажи параметры"))
        XCTAssertTrue(next.allSatisfy { $0.title.split(separator: "\n").count == 2 })
        XCTAssertEqual(next[1].title, "Покажи, когда придут купоны\nи сколько я получу по портфелю")
        XCTAssertEqual(next[2].title, "Проверь, есть ли в портфеле\nкомпании с долей выше лимита")
    }

    func testTooSmallBudgetLeadsToTheMoneyQuestionNotToASelectionMenu() {
        let messages = [
            ChatMsg(me: true, text: "Купи что то на 19 руб"),
            ChatMsg(me: false, text: "Бюджет покупки — 19 ₽. Среди подходящих выпусков самый дешёвый лот стоит 235 ₽ с НКД. На указанный бюджет его не купить. Увеличьте сумму покупки или измените условия подбора — заявки не подготовлены."),
        ]
        XCTAssertEqual(titles(messages), ["Сколько свободно на счёте?", "Что у меня в портфеле?"])
        // «Не удалось распределить лоты» — тоже про сумму, а не сбой ответа: «Повторить вопрос» здесь не нужен.
        let lots = [ChatMsg(me: true, text: "Купи облигации на 240 ₽"),
                    ChatMsg(me: false, text: "На бюджет 240 ₽ не удалось распределить целые лоты с учётом ограничений профиля. Заявки не подготовлены; можно изменить сумму или условия подбора.")]
        XCTAssertEqual(titles(lots), ["Сколько свободно на счёте?", "Что у меня в портфеле?"])
    }

    func testSelectionOffersNarrowingButNotTheConditionAlreadyAsked() {
        var reply = ChatMsg(me: false, text: "Подобрал 5 выпусков.")
        reply.table = BTable(title: "Подборка", columns: ["Выпуск"], rows: [], notes: nil)
        XCTAssertEqual(titles([ChatMsg(me: true, text: "Подбери ОФЗ до 2029 года"), reply]), ["Рейтинг от AA"])
        XCTAssertEqual(titles([ChatMsg(me: true, text: "Подбери облигации"), reply]), ["Только ОФЗ", "Рейтинг от AA", "Погашение до 2 лет"])
    }

    func testPortfolioQuestionsContinueWithPortfolioTopics() {
        XCTAssertEqual(titles([ChatMsg(me: true, text: "Что у меня в портфеле?"), ChatMsg(me: false, text: "На счёте 21 выпуск.")]),
                       ["Ближайшие купоны", "Оферты и погашения", "Доли компаний"])
        XCTAssertEqual(titles([ChatMsg(me: true, text: "Когда придут купоны?"), ChatMsg(me: false, text: "Ближайший купон — 20.11.2026.")]),
                       ["Налог с купонов", "Оферты и погашения"])
    }

    func testOffTopicRefusalAndFailureGetTheirOwnContinuations() {
        XCTAssertEqual(titles([ChatMsg(me: true, text: "Погода"), ChatMsg(me: false, text: "Я работаю только с облигациями. Могу подобрать выпуски.")], profile: false),
                       ["Подобрать облигации", "Что у меня в портфеле?"])
        let failed = chatFollowUps([ChatMsg(me: true, text: "Сравни ОФЗ 26238 и 26243"), ChatMsg(me: false, text: "Не удалось получить ответ. Попробуйте ещё раз.")], hasProfile: true)
        XCTAssertEqual(failed.first, ChatContextAction(title: "Повторить вопрос", prompt: "Сравни ОФЗ 26238 и 26243"))
    }

    func testInstructionCardOffersADraftNotASentMessage() {
        var reply = ChatMsg(me: false, text: "Понял поручение: купоны реинвестировать.")
        reply.instruction = BInstructionCard(kind: "coupons", text: "Купоны реинвестировать", title: "Купоны", value: "реинвестировать", effect: "Изменит профиль: купоны")
        let actions = chatFollowUps([ChatMsg(me: true, text: "Купоны реинвестируй"), reply], hasProfile: true)
        XCTAssertEqual(actions.first?.draft, true)
        XCTAssertEqual(actions.first?.prompt, "Поручение: ")
    }

    func testPriceAndNewsAnalysisContinuesAboutTheSameIssue() {
        let messages = [ChatMsg(me: true, text: "Разбери график ОФЗ 26232"),
                        ChatMsg(me: false, text: "За закрытия цена +0.07%, RGBI -0.38%. Источник цен: Московская биржа.")]
        XCTAssertEqual(titles(messages), ["Параметры выпуска", "Доля в портфеле"])
    }

    func testNothingIsOfferedWhileTheAgentHasNotAnsweredAndRowsAreCapped() {
        XCTAssertTrue(chatFollowUps([ChatMsg(me: true, text: "Что у меня в портфеле?")], hasProfile: true).isEmpty)
        XCTAssertEqual(cappedReplies(["a", "b", "c", "d", "e", "Назад"]), ["a", "b", "c", "Назад"])
        XCTAssertEqual(cappedReplies(["a", "b", "Назад"]), ["a", "b", "Назад"])
    }

    func testRepliesAreTrimmedToTwoRowsKeepingTheNavigationButton() {
        // Четыре кнопки по 180 pt при ширине 400 pt заняли бы два ряда по две — подходит.
        XCTAssertEqual(repliesFittingRows(["a", "b", "c", "Все темы"], widths: [180, 180, 180, 180], available: 400), ["a", "b", "c", "Все темы"])
        // По 250 pt в ряд помещается одна: остаются первая и переход.
        XCTAssertEqual(repliesFittingRows(["a", "b", "c", "Все темы"], widths: [250, 250, 250, 250], available: 400), ["a", "Все темы"])
    }

    func testHistoryRowWithoutAPaperGetsAnIconEvenFromAnOlderServer() {
        XCTAssertEqual(dealIcon(BDeal(id: "1", kind: "Пополнение", name: nil, amount: 1100)), "money_in")
        let oldFee = BDeal(id: "2", kind: "Удержание комиссии за операцию", name: "TCS60A101X76", amount: -0.09)
        XCTAssertEqual(dealIcon(oldFee), "fee")   // старый сервер присылает у комиссии код бумаги вместо названия
        XCTAssertEqual(dealTitle(oldFee, icon: "fee"), "Комиссия за операцию")
        XCTAssertTrue(looksLikeInstrumentCode("TCS70A10A1L8") && looksLikeInstrumentCode("TOFZ@2026"))
        XCTAssertFalse(looksLikeInstrumentCode("ОФЗ 26241") || looksLikeInstrumentCode("Т-Капитал ОФЗ") || looksLikeInstrumentCode("SBER"))
        XCTAssertNil(dealIcon(BDeal(id: "3", kind: "Продажа", name: "Т-Капитал ОФЗ", amount: 13.88)))
        XCTAssertEqual(dealIcon(BDeal(id: "4", kind: "Комиссия за операцию", name: "Крупнейшие компании РФ", icon: "fee", amount: -0.09)), "fee")
    }
}
