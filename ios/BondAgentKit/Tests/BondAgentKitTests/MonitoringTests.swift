import XCTest
@testable import BondAgentKit

/// Раздел «Мониторинг»: раскладка событий по блокам, главный ответ и подписи.
final class MonitoringTests: XCTestCase {
    private func event(_ id: String, _ kind: String, _ status: String, papers: [String] = [], sell: Double? = nil, buy: Double? = nil) -> BAgentEvent {
        var actions: [BAgentEvent.Action] = []
        if let sell { actions.append(.init(side: "sell", name: papers.first, quantity: 12, amount_rub: sell)) }
        if let buy { actions.append(.init(side: "buy", name: "ОФЗ 26238", quantity: 13, amount_rub: buy)) }
        return BAgentEvent(id: id, created_at: "2026-11-30T06:40:00Z", kind: kind, title: "Событие \(id)", status: status,
                           instruments: papers.map { .init(name: $0) }, actions: actions,
                           total_sell_rub: sell ?? 0, total_buy_rub: buy ?? 0)
    }

    func testEventsAreSortedIntoDecisionsWatchNoticesAndHistory() {
        let board = MonitoringBoard([
            event("a", "rating", "new", papers: ["ЕвроТранс7"], sell: 11_840, buy: 11_190),   // сделки готовы
            event("b", "credit_radar", "info", papers: ["МИРРИКО БО-01"]),                     // ранний сигнал
            event("c", "issuer_news", "info", papers: ["ГТЛК 2P-09"]),
            event("d", "cash", "info"),                                                        // напоминание
            event("e", "issuer_limit", "confirmed", papers: ["Самолет"], sell: 5_000),
            event("f", "rating", "dismissed", papers: ["Сегежа"], sell: 3_000),
            event("g", "issuer_news", "dismissed", papers: ["ГТЛК 2P-09"]),                    // скрытая новость решением не считается
            event("h", "rebalance", "failed", papers: ["ОФЗ"], sell: 1_000),                   // заявки не ушли: снова ждёт клиента
        ])
        XCTAssertEqual(board.decisions.map(\.id), ["a", "h"])
        XCTAssertEqual(board.watch.map(\.id), ["b", "c"])
        XCTAssertEqual(board.notices.map(\.id), ["d"])
        XCTAssertEqual(board.history.map(\.id), ["e", "f"])
    }

    func testTheAnswerSaysWhetherTheClientMustDecide() {
        func answer(_ events: [BAgentEvent], papers: Int = 5) -> [String] { let a = MonitoringBoard(events).answer(papers: papers); return [a.big, a.caption] }
        XCTAssertEqual(answer([]), ["Рисков нет", "5 бумаг без замечаний"])
        XCTAssertEqual(answer([], papers: 0), ["Рисков нет", "Бумаг на счёте нет"])
        XCTAssertEqual(answer([event("d", "cash", "info")], papers: 1), ["Рисков нет", "1 бумага без замечаний"])   // напоминание — не риск
        XCTAssertEqual(answer([event("b", "credit_radar", "info", papers: ["А"])]), ["1 сигнал", "Решения не требует"])
        let two = [event("a", "rating", "new", papers: ["А"], sell: 1), event("h", "issuer_limit", "new", papers: ["Б"], sell: 1),
                   event("b", "credit_radar", "info", papers: ["В"])]
        XCTAssertEqual(answer(two), ["2 решения", "Ждут вашего подтверждения"])
        XCTAssertEqual(answer(Array(two.prefix(1))), ["1 решение", "Ждёт вашего подтверждения"])
    }

    func testCoverageSplitsTheAccountIntoWaitingWatchedAndClearPapers() {
        let board = MonitoringBoard([
            event("a", "issuer_limit", "new", papers: ["ВИС ФИНАНС БО-П13"], sell: 964),      // продажа ждёт решения
            event("b", "credit_radar", "info", papers: ["МИРРИКО БО-01", "ВИС ФИНАНС БО-П13"]), // вторая бумага уже ждёт решения
            event("c", "cash", "new", papers: ["ОФЗ 26238"], buy: 4_000),                      // покупка бумаг счёта не затрагивает
            event("d", "maturity", "info", papers: ["ГТЛК 2P-09"]),                            // напоминание — не риск
        ])
        let coverage = MonitoringCoverage(board: board, positions: [
            ("ВИС ФИНАНС БО-П13", 1_928), ("Миррико БО-01 ", 980), ("ГТЛК 2P-09", 3_000), ("ОФЗ 26238", 4_000), ("Погашенная", 0),
        ])
        // Считаются бумаги, а не их стоимость: бумага на 4 000 ₽ весит столько же, сколько на 980 ₽.
        XCTAssertEqual([coverage.decisions, coverage.watch, coverage.clear], [1, 1, 2])
        XCTAssertEqual(MonitoringCoverage.papers(coverage.clear), "2 бумаги")
        XCTAssertEqual(MonitoringCoverage.papers(1), "1 бумага")
        XCTAssertEqual(MonitoringCoverage.papers(5), "5 бумаг")
    }

    func testDealRowsNameTheSideThePiecesAndTheAmount() {
        var many = event("r", "rebalance", "new", papers: ["А"], sell: 11_840, buy: 11_190)
        many.actions?.append(.init(side: "sell", name: "Б", quantity: 3, amount_rub: 160))
        XCTAssertEqual(MonitoringText.legs(many).map(\.label), ["Продать 15 шт · 2 бумаги", "Купить 13 шт"])
        XCTAssertEqual(MonitoringText.legs(many).map(\.value), [rub(12_000), rub(11_190)])
        XCTAssertTrue(MonitoringText.legs(event("b", "credit_radar", "info", papers: ["А"])).isEmpty)
        XCTAssertEqual(MonitoringText.icon(event("d", "cash", "info")), "rublesign")
        XCTAssertEqual(MonitoringText.icon(event("d", "something_new", "info")), "bell.fill")
    }

    func testANoticeAboutTheSameFactIsNotRepeatedNextToItsProposal() {
        let alert = event("n", "rating", "info", papers: ["ЕвроТранс7"])             // уведомление, по которому пришёл пуш
        let proposal = event("p", "rating", "new", papers: ["ЕвроТранс7"], sell: 11_840)
        let other = event("o", "rating", "info", papers: ["Сегежа 3P1R"])            // другая бумага остаётся в наблюдении
        let board = MonitoringBoard([alert, proposal, other])
        XCTAssertEqual(board.decisions.map(\.id), ["p"])
        XCTAssertEqual(board.watch.map(\.id), ["o"])
        XCTAssertEqual(MonitoringBoard.proposal(for: alert, in: [alert, proposal, other])?.id, "p")
        XCTAssertNil(MonitoringBoard.proposal(for: other, in: [alert, proposal, other]))
        XCTAssertNil(MonitoringBoard.proposal(for: event("x", "issuer_limit", "info", papers: ["ЕвроТранс7"]), in: [proposal]))   // другой вид события
        // Уведомление без бумаг связываем, только если предложение такого вида одно.
        XCTAssertEqual(MonitoringBoard.proposal(for: event("y", "rating", "info"), in: [proposal])?.id, "p")
        XCTAssertNil(MonitoringBoard.proposal(for: event("y", "rating", "info"), in: [proposal, event("q", "rating", "new", papers: ["Б"], sell: 1)]))
    }

    func testAPushAboutAProposalShowsThatProposalItself() {
        let pushed = event("p", "issuer_limit", "new", papers: ["ВИС ФИНАНС БО-П13"], sell: 964)
        // В ленте есть другое предложение того же вида с той же бумагой: пуш всё равно открывает своё.
        let neighbour = event("q", "issuer_limit", "new", papers: ["ВИС ФИНАНС БО-П13"], sell: 500)
        XCTAssertEqual(MonitoringBoard.shown(for: pushed, in: [neighbour, pushed]).id, "p")
        // Уведомление о факте заменяется предложением по тому же факту, а без него остаётся само.
        let alert = event("n", "issuer_limit", "info", papers: ["ВИС ФИНАНС БО-П13"])
        XCTAssertEqual(MonitoringBoard.shown(for: alert, in: [pushed]).id, "p")
        XCTAssertEqual(MonitoringBoard.shown(for: alert, in: []).id, "n")
    }

    func testProcessedNewsBecomeArchiveRowsLinkedToTheClientPapers() throws {
        let archive = BNewsArchive(items: [
            .init(id: "a", title: "АФК Система выплатила купон", source: "Финмаркет", url: "https://www.finmarket.ru/news/12",
                  published_at: "2026-11-29T09:00:00Z", issuers: [.init(name: "АФК Система", isin: "RU000A10BY94")],
                  facts: [.init(label: "Источник", value: "Финмаркет")]),
            .init(id: "b", title: "Ростелеком\nразместил облигации", source: "Московская биржа", url: nil,
                  published_at: "2026-11-20T09:00:00Z", issuers: [.init(name: "Ростелеком", isin: "RU000A10BG13")]),
            .init(id: "c", title: "Уже в ленте", source: "Эксперт РА", url: "https://raexpert.ru/releases/1",
                  published_at: "2026-11-19T21:00:00Z", issuers: [.init(name: "РЖД", isin: "RU000A10C8C0")]),
        ], checked_at: "2026-11-30T02:00:00Z", processed: 143, days: 30)
        let positions = try JSONDecoder().decode([BOverviewPosition].self, from: Data(
            #"[{"name":"Система 001P-22","ticker":"RU000A10BY94","logo":"sistema.png","quantity":5,"value":5000},{"name":"ОФЗ 26238","isin":"RU000A1038V6","quantity":3,"value":2100}]"#.utf8))
        var active = event("x", "issuer_news", "info", papers: ["РЖД 1Р-38R"])
        active.source_url = "https://raexpert.ru/releases/1"
        let rows = NewsArchive.events(archive, positions: positions, shown: [active])
        XCTAssertEqual(rows.map(\.id), ["news-archive-a", "news-archive-b"])   // порядок сервера, без публикации из ленты
        XCTAssertEqual(rows[0].instruments, [.init(name: "Система 001P-22", logo: "sistema.png")])
        XCTAssertEqual(rows[1].instruments, [])
        XCTAssertTrue(rows.allSatisfy { $0.status == NewsArchive.status && $0.kind == "issuer_news" && !$0.waits })
        // Архив в раскладке раздела не участвует: это не сигнал и не решение.
        let utc = try XCTUnwrap(TimeZone(identifier: "UTC")), now = try XCTUnwrap(MonitoringText.date("2026-11-30T12:00:00Z"))
        XCTAssertEqual(NewsArchive.subtitle(rows[0], now: now, timeZone: utc), "В портфеле · вчера")
        XCTAssertEqual(NewsArchive.subtitle(rows[1], now: now, timeZone: utc), "Ростелеком · 20 ноября")
        // Сервер без списка эмитентов имени не присылает: в подписи остаётся источник.
        let unnamed = BNewsArchive(items: [.init(id: "d", title: "Новость", source: "Московская биржа",
                                                 published_at: "2026-11-20T09:00:00Z", issuers: [.init(name: "", isin: "RU000A10ZZZ0")])])
        XCTAssertEqual(NewsArchive.subtitle(NewsArchive.events(unnamed, positions: [])[0], now: now, timeZone: utc), "Московская биржа · 20 ноября")
        XCTAssertEqual(NewsArchive.caption(archive), "Разобрано 143 публикации за 30 дней")
        XCTAssertEqual(NewsArchive.caption(BNewsArchive(processed: 1, days: 30)), "Разобрана 1 публикация за 30 дней")
        XCTAssertEqual(NewsArchive.caption(nil), "")
        XCTAssertEqual(NewsArchive.question(rows[0]), "Разбери новость «АФК Система выплатила купон»\n[Публикация](https://www.finmarket.ru/news/12)")
        XCTAssertEqual(NewsArchive.question(rows[1]), "Разбери новость «Ростелеком разместил облигации»")
        XCTAssertEqual(MonitoringText.icon(rows[1]), "newspaper.fill")
        XCTAssertEqual(NewsArchive.events(nil, positions: positions), [])
    }

    func testOnlyAnOrdinaryWebAddressOpensAsTheSource() {
        var news = event("c", "issuer_news", "info", papers: ["А"])
        XCTAssertNil(MonitoringText.sourceLink(news))
        news.source_url = "https://www.finmarket.ru/news/12"
        XCTAssertEqual(MonitoringText.sourceLink(news)?.host, "www.finmarket.ru")
        for bad in ["tbonds://open", "javascript:alert(1)", "file:///etc/hosts", "https://", "не адрес"] {
            news.source_url = bad
            XCTAssertNil(MonitoringText.sourceLink(news), bad)
        }
    }

    func testSummaryNamesWhatTheAgentOffers() {
        XCTAssertEqual(MonitoringText.summary(event("a", "rating", "new", papers: ["А"], sell: 11_840, buy: 11_190)),
                       "Продать 12 шт на \(rub(11_840)) · Купить 13 шт на \(rub(11_190))")
        XCTAssertEqual(MonitoringText.summary(event("a", "rating", "new", papers: ["А"], sell: 11_840)), "Продать 12 шт на \(rub(11_840))")
        XCTAssertEqual(MonitoringText.summary(event("b", "credit_radar", "info", papers: ["А"])), "")
    }

    func testARowNamesTheKindOnlyWhenTheTitleDoesNot() throws {
        let moscow = try XCTUnwrap(TimeZone(identifier: "Europe/Moscow"))
        let now = try XCTUnwrap(MonitoringText.date("2026-11-30T15:00:00Z"))
        var radar = event("b", "credit_radar", "info", papers: ["А"])
        radar.title = "МИРРИКО БО-01 — спред вырос на 140 б.п."
        XCTAssertEqual(MonitoringText.subtitle(radar, now: now, timeZone: moscow), "Ранний сигнал · сегодня")
        var news = event("c", "issuer_news", "info", papers: ["А"])
        news.title = "ГТЛК 2P-09 — новость эмитента"
        XCTAssertEqual(MonitoringText.subtitle(news, now: now, timeZone: moscow), "сегодня")
    }

    func testTagsAndOutcomes() {
        XCTAssertEqual(MonitoringText.tag(event("b", "credit_radar", "info")), "Ранний сигнал")
        XCTAssertEqual(MonitoringText.tag(event("b", "issuer_weekly_risk", "info")), "Недельный сигнал")
        XCTAssertTrue(MonitoringText.isEarlySignal(event("b", "issuer_weekly_risk", "info")))
        XCTAssertFalse(MonitoringText.isEarlySignal(event("b", "rating", "info")))
        XCTAssertEqual(MonitoringText.tag(event("b", "something_new", "info")), "Событие")   // новый вид с сервера не ломает экран
        XCTAssertEqual(MonitoringText.outcome(event("e", "rating", "confirmed")), "Заявки отправлены")
        XCTAssertEqual(MonitoringText.outcome(event("e", "rating", "dismissed")), "Отклонено")
        XCTAssertEqual(MonitoringText.outcome(event("e", "rating", "new")), "")
    }

    func testCaptionSaysHowManyPapersWereCheckedAndWhen() throws {
        let moscow = try XCTUnwrap(TimeZone(identifier: "Europe/Moscow"))
        let now = try XCTUnwrap(MonitoringText.date("2026-11-30T15:00:00Z"))
        XCTAssertEqual(MonitoringText.caption(checkedAt: "2026-11-30T06:40:00Z", papers: 6, now: now, timeZone: moscow), "6 бумаг проверено сегодня в 09:40")
        XCTAssertEqual(MonitoringText.caption(checkedAt: "2026-11-29T06:40:00.123Z", papers: 1, now: now, timeZone: moscow), "1 бумага проверена вчера в 09:40")
        XCTAssertEqual(MonitoringText.caption(checkedAt: "2026-11-20T06:40:00Z", papers: 3, now: now, timeZone: moscow), "3 бумаги проверены 20 ноября в 09:40")
        XCTAssertEqual(MonitoringText.caption(checkedAt: "2026-11-30T06:40:00Z", now: now, timeZone: moscow), "Проверено сегодня в 09:40")
        XCTAssertEqual(MonitoringText.caption(checkedAt: nil, papers: 6, now: now, timeZone: moscow), "Проверка ещё не проводилась")
        XCTAssertEqual(MonitoringText.when("2026-11-30T06:40:00Z", timeZone: moscow), "30 ноября, 09:40")
        XCTAssertEqual(MonitoringText.day("2026-11-30T06:40:00Z", now: now, timeZone: moscow), "сегодня")
        XCTAssertEqual(MonitoringText.day("2026-11-29T22:40:00Z", now: now, timeZone: moscow), "сегодня")   // в Москве уже 30 ноября
        XCTAssertEqual(MonitoringText.day("2026-11-20T06:40:00Z", now: now, timeZone: moscow), "20 ноября")
        XCTAssertEqual(MonitoringText.day(nil, now: now, timeZone: moscow), "")
    }
}

/// Экран «Уведомления агента»: состояние уведомлений и значения с готовыми вариантами.
final class MonitoringChoicesTests: XCTestCase {
    func testStatusAnswersWhetherTheAgentNotifies() {
        let on = MonitoringStatus(activation: "active", available: true, production: false, minutes: 15)
        XCTAssertEqual([on.answer, on.caption], ["Включены", "Проверка каждые 15 минут"])
        XCTAssertEqual(on.action, .stop)
        XCTAssertEqual(MonitoringStatus(activation: "active", available: true, production: true, minutes: 15).caption, "Сделки и недельные сигналы")
        let paused = MonitoringStatus(activation: "paused", available: false, production: false, minutes: 15)
        XCTAssertEqual([paused.answer, paused.caption], ["Приостановлены", "Служба сейчас недоступна"])
        XCTAssertEqual(paused.action, .stop)
        let off = MonitoringStatus(activation: "draft", available: true, production: false, minutes: 15)
        XCTAssertEqual([off.answer, off.caption], ["Выключены", "Агент не сообщает о событиях"])
        XCTAssertEqual(off.action, .start)
        let none = MonitoringStatus(activation: "draft", available: false, production: true, minutes: 15)
        XCTAssertEqual([none.answer, none.caption], ["Недоступны", "Фоновые проверки недоступны"])
        XCTAssertNil(none.action)
    }

    func testValuesReadAsPlainWords() {
        XCTAssertEqual(MonitoringChoice.interval.text(5), "каждые 5 минут")
        XCTAssertEqual(MonitoringChoice.interval.text(60), "каждый час")
        XCTAssertEqual(MonitoringChoice.issuerShare.text(10), "10%")
        XCTAssertEqual(MonitoringChoice.reminder.text(3), "за 3 дня")
        XCTAssertEqual(MonitoringChoice.reminder.text(7), "за 7 дней")
        XCTAssertEqual(MonitoringChoice.freeCash.text(10_000), "от \(rub(10_000))")
        XCTAssertEqual(MonitoringChoice.stale.text(30), "30 минут")
        XCTAssertEqual(MonitoringChoice.stale.text(180), "3 часа")
        XCTAssertEqual(MonitoringChoice.cooldown.text(60), "раз в час")
        XCTAssertEqual(MonitoringChoice.cooldown.text(720), "раз в 12 часов")
        XCTAssertEqual(MonitoringChoice.cooldown.text(1_440), "раз в сутки")
    }

    func testAnOwnEarlierValueStaysAmongTheOptions() {
        XCTAssertEqual(MonitoringChoice.issuerShare.options(current: 10), [5, 10, 15, 20, 25])
        XCTAssertEqual(MonitoringChoice.issuerShare.options(current: 12), [5, 10, 12, 15, 20, 25])
    }

    func testAValueRowIsShownOnlyWithItsCheckAndWritesItsOwnField() {
        var settings = BMonitoringSettings()
        settings.categories.free_cash = false
        settings.push_enabled = false
        XCTAssertFalse(MonitoringChoice.freeCash.shown(settings))
        XCTAssertFalse(MonitoringChoice.cooldown.shown(settings))
        XCTAssertTrue(MonitoringChoice.interval.shown(settings))
        XCTAssertTrue(MonitoringChoice.reminder.shown(settings))
        for (i, choice) in MonitoringChoice.allCases.enumerated() { settings[keyPath: choice.path] = 100 + i }
        XCTAssertEqual([settings.schedule.portfolio_minutes, settings.thresholds.issuer_share_pct, settings.thresholds.reminder_days,
                        settings.thresholds.free_cash_rub, settings.thresholds.stale_after_minutes, settings.thresholds.cooldown_minutes],
                       [100, 101, 102, 103, 104, 105])
    }

    /// Ручной тест 3 декабря 2026: после покупки портфеля приложение само открыло «Мониторинг»
    /// с предложением вложить те же 11 985 ₽, которые только что ушли на портфель.
    func testOfferToInvestJustSpentMoneyDoesNotPullTheClientToMonitoring() {
        let sent = MonitoringText.date("2026-12-03T19:45:00Z")!
        func ev(_ kind: String, _ at: String?) -> BAgentEvent { BAgentEvent(id: kind, created_at: at, kind: kind, status: "new") }
        XCTAssertTrue(AppStore.spentOffer(ev("cash", "2026-12-03T19:42:07Z"), sentAt: sent))      // до покупки
        XCTAssertTrue(AppStore.spentOffer(ev("gov_share", "2026-12-03T19:46:30.5Z"), sentAt: sent)) // счёт ещё не обновился
        XCTAssertTrue(AppStore.spentOffer(ev("cash", nil), sentAt: sent))
        XCTAssertFalse(AppStore.spentOffer(ev("cash", "2026-12-03T19:48:00Z"), sentAt: sent))     // новые деньги, например купон
        XCTAssertFalse(AppStore.spentOffer(ev("rating", "2026-12-03T19:42:00Z"), sentAt: sent))   // риск по бумаге — показываем
        XCTAssertFalse(AppStore.spentOffer(ev("cash", "2026-12-03T19:42:00Z"), sentAt: nil))      // покупки не было
    }
}
