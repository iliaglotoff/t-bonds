import XCTest
@testable import BondAgentKit

/// These examples are byte-for-byte shared with the backend, not Swift-shaped mocks.
final class APIContractTests: XCTestCase {
    private func fixtures() throws -> [String: Any] {
        let url = try XCTUnwrap(Bundle.module.url(forResource: "v1", withExtension: "json", subdirectory: "Fixtures"))
        return try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
    }

    private func decode<T: Decodable>(_ type: T.Type, _ object: Any) throws -> T {
        try JSONDecoder().decode(type, from: JSONSerialization.data(withJSONObject: object))
    }

    private func check(_ operation: String, _ json: [String: Any]) throws {
        switch operation {
        case "PUT /v1/push/device", "DELETE /v1/push/device":
            _ = try decode(BackendClient.Empty.self, json)
            XCTAssertEqual(json["ok"] as? Bool, true)
        case "POST /v1/accounts/{account_id}/test-alert":
            let scheduled = try decode(BTestAlert.self, json)
            XCTAssertEqual(scheduled.event_id.count, 32)
            XCTAssertGreaterThan(scheduled.deliver_after, 0)
        case "GET /v1/agent/alerts/{event_id}":
            let result = try decode(BAgentEventWrap.self, json)
            XCTAssertEqual(result.event?.kind, "monitor_test")
            XCTAssertEqual(result.event?.actions?.isEmpty, true)
        case "GET /v1/agent/news-archive":
            let archive = try decode(BNewsArchive.self, json)
            XCTAssertEqual(archive.processed, 143)
            XCTAssertEqual(archive.items.first?.issuers, [.init(name: "АФК Система", isin: "RU000A10BY94")])
            XCTAssertEqual(archive.items.first?.facts?.last, .init(label: "Дата торгов", value: "27.11.2026"))
            XCTAssertNil(archive.items.last?.url)   // публикация без адреса остаётся в архиве
        case "GET /v1/accounts/{account_id}/monitoring-settings", "PUT /v1/accounts/{account_id}/monitoring-settings":
            let result = try decode(BMonitoringSettingsResponse.self, json)
            XCTAssertEqual(result.account_id, "account-contract")
            XCTAssertEqual(result.activation_status, "draft")
            XCTAssertFalse(result.background_active)
            XCTAssertFalse(result.push_available)
            XCTAssertFalse(result.autonomous_trading)
            XCTAssertTrue(result.confirmation_required)
            let restored = try JSONDecoder().decode(BMonitoringSettings.self, from: JSONEncoder().encode(result.settings))
            XCTAssertEqual(restored, result.settings)
            if result.environment == "production" {
                XCTAssertEqual(result.settings.permissions.daily_ai_budget_rub, 50)
                XCTAssertTrue(result.settings.permissions.prepare_proposals)
            } else { XCTAssertFalse(result.settings.enabled) }
        case "GET /v1/order/instruments":
            let result = try decode(BOrderInstruments.self, json)
            XCTAssertEqual(result.instruments.first?.name, "ОФЗ 26241")
        case "GET /v1/order/form":
            let result = try decode(BOrderForm.self, json)
            XCTAssertEqual(result.instrument.id, "SU26241RMFS8_TQOB")
            XCTAssertEqual(result.lot_size, 1)
            if result.suggested_price == nil { XCTAssertNil(result.available_lots) }
            else { XCTAssertEqual(result.suggested_price, "82.15"); XCTAssertEqual(result.accrued_rub, 12.5) }
        case "GET /v1/health": _ = try decode(BackendClient.Health.self, json)
        case "POST /v1/auth/register", "POST /v1/auth/login": _ = try decode(BackendClient.Session.self, json)
        case "GET /v1/auth/me": _ = try decode(BackendClient.Me.self, json)
        case "GET /v1/state": _ = try decode(BackendClient.ProfileState.self, json)
        case "PUT /v1/state": _ = try decode(BackendClient.StateRevision.self, json)
        case "GET /v1/chat/history":
            let history = try decode(BackendClient.ChatHistory.self, json)
            XCTAssertEqual(history.messages.first?.message.order, "36464b63-1d3e-4d03-a877-3bad81a0bbfd")
            XCTAssertNil(history.messages.last?.message.order)
            XCTAssertEqual(history.messages.last?.message.rebalance?.event.status, "confirmed")
        case "GET /v1/model", "PUT /v1/model": _ = try decode(BModelInfo.self, json)
        case "GET /v1/accounts": _ = try decode(BackendClient.Accounts.self, json)
        case "POST /v1/accounts": _ = try decode(BackendClient.NewAccount.self, json)
        case "GET /v1/accounts/{account_id}/portfolio": _ = try decode(BPortfolio.self, json)
        case "GET /v1/accounts/{account_id}/overview":
            let overview = try decode(BOverview.self, json)
            XCTAssertEqual(overview.series.count, 2) // tolerant decoder must not silently drop valid points
            XCTAssertNotNil(overview.series.first?.date)
            XCTAssertNotNil(overview.series.last?.date)
            XCTAssertEqual(overview.positions.count, 2)
            XCTAssertEqual(overview.positions.map(\.issuer), ["ОФЗ", "ХК Новотранс"])
            XCTAssertEqual(overview.positions.map(\.rating), [nil, "A+"]) // у ОФЗ рейтинга нет — сервер его не выдумывает
            XCTAssertEqual(overview.positions.map(\.sector), ["Государство", "Транспорт"])
            XCTAssertEqual(overview.issuers.count, 1)
            XCTAssertEqual(overview.issuer_limit_pct, 10)
            XCTAssertEqual(overview.total, 14261.17, accuracy: 0.001)
            XCTAssertEqual(overview.other_assets.map(\.ticker), ["MTLRP"])
            XCTAssertEqual(overview.other_assets.first?.instrument_type, "share")
            XCTAssertEqual(overview.other_assets.first?.value ?? 0, 371, accuracy: 0.001)
        case "GET /v1/declaration", "PUT /v1/declaration", "POST /v1/declaration/confirm": _ = try decode(BackendClient.Declaration.self, json)
        case "POST /v1/chat":
            let reply = try decode(BChatReply.self, json)
            if let plan = reply.rebalance {
                XCTAssertEqual(plan.account_id, "account-contract")
                XCTAssertEqual(plan.event.kind, "rebalance")
                let restored = try JSONDecoder().decode(BRebalancePlan.self, from: JSONEncoder().encode(plan))
                XCTAssertEqual(restored, plan)
            }
        case "GET /v1/chat/suggestion": _ = try decode(BackendClient.Suggestion.self, json)
        case "GET /v1/order", "POST /v1/order/manual", "POST /v1/order/cancel", "POST /v1/order/confirm":
            let result = try decode(BackendClient.OrderWrap.self, json)
            if let order = result.order { XCTAssertEqual(order.price, "95.500000001") }
        case "POST /v1/order/estimate": _ = try decode(BackendClient.Estimate.self, json)
        case "GET /v1/basket", "POST /v1/basket/confirm", "POST /v1/basket/cancel":
            let result = try decode(BackendClient.BasketWrap.self, json)
            if let basket = result.basket {
                XCTAssertEqual(basket.order_type, "ORDER_TYPE_LIMIT")
                XCTAssertNotNil(basket.legs?.first?.price_pct)
            }
        case "GET /v1/portfolio/reminders":
            let result = try decode(BackendClient.Reminders.self, json)
            XCTAssertEqual(result.reminders.count, 1)
            XCTAssertEqual(result.reminders.first?.days_left, 4)
        case "GET /v1/orders/active":
            let active = try decode(BackendClient.Active.self, json)
            XCTAssertEqual(active.orders.first?.kind, "stop")        // отложенная заявка идёт первой
            XCTAssertEqual(active.orders.first?.stop_price, "8000")
            XCTAssertEqual(active.orders.first?.accrued_rub, 3.16)
            XCTAssertEqual(active.orders.last?.logo, "ofz.png")      // карточке заявки нужны логотип и штуки
            XCTAssertEqual(active.orders.last?.quantity, 2)
            XCTAssertEqual(active.orders.last?.code, "RU000A1038V6")
        case "GET /v1/orders/{order_id}/change-form":
            let form = try decode(BOrderChangeForm.self, json)
            XCTAssertEqual(form.lots, 2)
            XCTAssertEqual(form.price, "95.5")
            XCTAssertEqual(form.price_type, "PRICE_TYPE_POINT")
            XCTAssertEqual(form.price_step, "0.01")
            XCTAssertEqual(form.last_price, "95.62")
            XCTAssertEqual(form.buy_money_rub, 4085)
        case "GET /v1/orders/{order_id}/state", "POST /v1/orders/{order_id}/replace", "POST /v1/orders/{order_id}/cancel",
             "POST /v1/stop-orders/{order_id}/cancel": _ = try decode(BackendClient.StateWrap.self, json)
        case "GET /v1/orders/history":
            let history = try decode(BackendClient.History.self, json)
            XCTAssertEqual(history.deals?.count, 3)
            // Экран «Операции»: раздел для фильтров, вид бумаги для заголовка и результат продажи.
            XCTAssertEqual(history.deals?.first?.category, "trade")
            XCTAssertEqual(history.deals?.first?.instrument_type, "bond")
            XCTAssertEqual(history.deals?[1].result_rub, -0.75)
            XCTAssertEqual(history.deals?[1].result_pct, 0.08)
            XCTAssertEqual(history.deals?.first?.price, 955)            // окно операции: цена, НКД, комиссия, сделки
            XCTAssertEqual(history.deals?.first?.accrued_rub, 5.5)
            XCTAssertEqual(history.deals?.first?.fee_rub, 2.87)
            XCTAssertEqual(history.deals?.first?.trades?.first?.quantity, 2)
            XCTAssertNil(history.deals?.first?.icon)                 // сделка с бумагой — логотип бумаги
            XCTAssertEqual(history.deals?.last?.icon, "money_in")   // пополнение — свой значок
            XCTAssertEqual(history.deals?.first?.amount, -1915.5)
        case "POST /v1/portfolio/build":
            let build = try decode(BBuild.self, json)
            XCTAssertNotNil(build.basket)
            XCTAssertEqual(build.cash, 2000)
        case "GET /v1/readiness": _ = try decode(JSONValue.self, json) // operational endpoint, not displayed by iOS
        case "GET /v1/knowledge": _ = try decode(BKnowledge.self, json)
        case "POST /v1/knowledge/search": _ = try decode(BackendClient.Hits.self, json)
        case "GET /v1/knowledge/chunks": _ = try decode(BackendClient.Chunks.self, json)
        case "POST /v1/knowledge/documents", "POST /v1/knowledge/text": _ = try decode(BIngest.self, json)
        case "POST /v1/chat/attachments":
            let message = try decode(SavedChatMessage.self, json).message
            XCTAssertTrue(message.me)
            XCTAssertEqual(message.attachment?.filename, "Portfolio.csv")
            XCTAssertEqual(message.attachment?.rows, 2)
        case "GET /v1/chat/attachments/{id}":
            let file = try decode(BChatAttachmentContent.self, json)
            XCTAssertEqual(file.filename, "Portfolio.csv")
            XCTAssertNotNil(Data(base64Encoded: file.content_base64))
        case "GET /v1/diagnostics/mcp": _ = try decode(BDiagnostics.self, json)
        case "POST /v1/profile/instructions", "DELETE /v1/profile/instructions/{instruction_id}":
            let profile = try XCTUnwrap(decode(BackendClient.Declaration.self, json).declaration)
            let decl = try XCTUnwrap(AppStore.declFromServer(profile))
            XCTAssertEqual(decl.kind, .moderate_conservative)
            XCTAssertEqual(decl.answers?["experience"], ["bonds", "stocks"])
        case "GET /v1/agent/feed", "POST /v1/agent/check":
            let feed = try decode(BAgentFeed.self, json)
            if operation == "GET /v1/agent/feed" {
                // Факты события и источник новости читаются настоящими типами; у события без них поля пустые.
                let limit = try XCTUnwrap(feed.events.first { $0.kind == "issuer_limit" })
                XCTAssertEqual(limit.facts?.map(\.label), ["Доля компании", "Лимит в профиле", "После продажи"])
                let news = try XCTUnwrap(feed.events.first { $0.kind == "issuer_news" })
                XCTAssertEqual(news.facts?.last, .init(label: "Дата торгов", value: "16.11.2026"))
                XCTAssertEqual(news.source_url, "https://www.finmarket.ru/news/12")
                XCTAssertNil(feed.events.first { $0.kind == "offer" }?.facts)
            }
            XCTAssertEqual(feed.events.count, operation == "GET /v1/agent/feed" ? 3 : 2)
            XCTAssertEqual(feed.events.first?.actions?.first?.quantity, 601)
            XCTAssertTrue(feed.events.first?.waits == true)   // предложение ждёт решения клиента
            XCTAssertFalse(feed.events.last?.waits == true)   // событие «к сведению» подтверждать нечем
        case "POST /v1/agent/events/{event_id}/confirm", "POST /v1/agent/events/{event_id}/dismiss":
            XCTAssertNotNil(try decode(BAgentEventWrap.self, json).event)
        case "GET /v1/trading-mode", "PUT /v1/trading-mode": _ = try decode(BTradingMode.self, json)
        case "GET /v1/bond-news":
            let feed = try decode(BBondNews.self, json)
            XCTAssertEqual(feed.articles.count, 1)
            XCTAssertEqual(feed.articles.first?.bonds.first?.ticker, "SU26241RMFS8")
            XCTAssertEqual(feed.sources.last?.available, false)
            let market = try XCTUnwrap(feed.articles.first?.bonds.first?.market)
            if market.observations == 0 {
                XCTAssertNil(market.correlation)
                XCTAssertNil(market.reaction)
            } else {
                XCTAssertEqual(try XCTUnwrap(market.correlation), 0.731, accuracy: 0.001)
                XCTAssertEqual(try XCTUnwrap(market.reaction?.excess_change_pp), 0.16, accuracy: 0.001)
            }
        case "GET /v1/bond-news/chart/{ticker}":
            let chart = try decode(BBondNewsChart.self, json)
            XCTAssertEqual(chart.ticker, "SU26241RMFS8")
            if chart.points.isEmpty {
                XCTAssertNil(chart.market.correlation)
                XCTAssertFalse(chart.note.isEmpty)
            } else {
                XCTAssertEqual(chart.points.first?.price_change_pct, 0)
                XCTAssertEqual(chart.events.first?.date, "2026-11-01")
                XCTAssertEqual(chart.events.first?.importance_reason, "Решение по ключевой ставке")
                XCTAssertNotNil(chart.events.first?.reaction)
                XCTAssertEqual(chart.market.correlation, 1)
            }
        case "GET /v1/accounts/{account_id}/taxes":
            let value = try decode(BTaxSummary.self, json)
            XCTAssertEqual(value.forecast_tax_rub, 14698.06)
            XCTAssertEqual(value.positions.first?.coupon_tax_rub, 370.96)
            XCTAssertNil(value.positions.last?.instrument_id)
            XCTAssertEqual(taxRows(value.positions, sale: true).map(\.tax), [312, 0])
            XCTAssertEqual(value.forecast_years?.map(\.year), [2026, 2027])
            XCTAssertEqual(value.progressive_from_year, 2027)
            XCTAssertEqual(value.scale?.map(\.rate_pct), [13, 15, 18, 20, 22])
            XCTAssertNil(value.scale?.last?.to_rub)
            XCTAssertEqual(value.positions.first?.coupons_by_year?.count, 2)
            XCTAssertEqual(value.realized_gain_rub, 310)
            XCTAssertEqual(value.sale_tax_paid_rub, 0)
        case "GET /v1/portfolio/constructor":
            let value = try decode(BConstructorRange.self, json)
            XCTAssertEqual(value.term_months, 24)
            let range = try XCTUnwrap(PortfolioConstructor.range(value, termMonths: 24))
            XCTAssertEqual(range, .init(min: 15.6, max: 18.9, profile: 18.4))
            XCTAssertNil(PortfolioConstructor.range(value, termMonths: 36))  // ответ на другой срок бегунку не годится
            // Что держит максимум, приходит готовыми строками; у ответа старого сервера этих полей нет.
            XCTAssertEqual(value.limits?.map(\.label), ["Рейтинг бумаг", "Срок", "На одну компанию", "Компаний не проходит"])
            XCTAssertEqual(value.limits?.last?.value, "38 из 52")
            XCTAssertEqual(value.limits_hint?.hasPrefix("Чтобы поднять максимум"), true)
        case "GET /v1/accounts/{account_id}/yield":
            let value = try decode(BPortfolioYield.self, json)
            XCTAssertEqual(value.after_tax_pct, 15.14)
        case "GET /v1/bonds":
            let catalog = try decode(BBondCatalog.self, json)
            XCTAssertEqual(catalog.picks.first?.logo, "novotrans.png")
            XCTAssertEqual(catalog.bonds.first?.gov, true)
        case "GET /v1/bonds/{instrument_id}/chart":
            let chart = try decode(BBondChart.self, json)
            XCTAssertEqual(chart.points.last?.price_pct, 97.07)
        case "GET /v1/bonds/{instrument_id}/orderbook":
            let book = try decode(BBondOrderBook.self, json)
            XCTAssertEqual(book.asks.first?.quantity, 40)
        case "GET /v1/bonds/{instrument_id}":
            let card = try decode(BBondCard.self, json)
            XCTAssertEqual(card.instrument_id, "RU000A105CM4_TQCB")
            XCTAssertNotNil(card.yield_pct)
            XCTAssertNil(card.coupons?.last?.amount_rub)
        case "POST /v1/auth/logout", "DELETE /v1/chat/history", "POST /v1/accounts/{account_id}/select", "POST /v1/accounts/{account_id}/pay-in": _ = try decode(BackendClient.Empty.self, json)
        default: XCTFail("Add native consumer coverage for \(operation)")
        }
    }

    func testAllSharedBackendResponsesDecodeInActualClientTypes() throws {
        let cases = try XCTUnwrap(fixtures()["cases"] as? [[String: Any]])
        XCTAssertEqual(cases.count, 82)
        for item in cases {
            let operation = try XCTUnwrap(item["method"] as? String) + " " + (try XCTUnwrap(item["path"] as? String))
            var response = try XCTUnwrap(item["response"] as? [String: Any])
            do {
                try check(operation, response)
                response["future_server_field"] = ["nested": [true, false]]
                try check(operation, response) // additive server changes are safe
            } catch { XCTFail("\(item["id"] ?? operation): \(error)") }
        }
    }

    func testStreamSnapshotsAndFinalResultDecode() throws {
        let document = try fixtures()
        let items = try XCTUnwrap(document["stream"] as? [[String: Any]])
        let events = try items.map { try decode(BChatStreamEvent.self, $0) }
        XCTAssertEqual(events.map(\.type), ["status", "text", "text", "done"])
        let final = try XCTUnwrap(events.last?.result)
        XCTAssertEqual(events[2].text, final.reply) // replace, do not concatenate
        XCTAssertTrue(final.events.isEmpty)
        XCTAssertNotNil(final.table)
        XCTAssertNotNil(final.basket)
        let error = try decode(BChatStreamEvent.self, XCTUnwrap(document["stream_error"]))
        XCTAssertEqual(error.type, "error")
        XCTAssertNotNil(error.text)
        XCTAssertNil(error.result)
    }

    func testMinimalLegacyChatReplyAndNullableWrappersRemainSupported() throws {
        _ = try decode(BChatReply.self, ["reply":"Ответ", "events":[]])
        _ = try decode(BackendClient.OrderWrap.self, ["order":NSNull()])
        _ = try decode(BackendClient.BasketWrap.self, ["basket":NSNull()])
        _ = try decode(BackendClient.Declaration.self, ["declaration":NSNull()])
    }

    @MainActor
    func testNonNullProfileUsesClientOwnedSnapshotWithoutLosingState() throws {
        let store = AppStore()
        store.chat = [ChatMsg(me: true, text: "Сохранённый диалог")]
        let snapshot = try JSONSerialization.jsonObject(with: JSONEncoder().encode(store.snapshot()))
        let profile = try decode(BackendClient.ProfileState.self, ["revision":7, "state":snapshot, "updated_at":1794657600])
        XCTAssertEqual(profile.revision, 7)
        XCTAssertEqual(profile.state?.chat.first?.text, "Сохранённый диалог")
    }
}
