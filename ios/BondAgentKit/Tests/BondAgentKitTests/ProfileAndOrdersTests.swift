import XCTest
@testable import BondAgentKit

private final class ProfileOrdersProtocol: URLProtocol, @unchecked Sendable {
    final class Handler: @unchecked Sendable {
        private let lock = NSLock()
        private var value: ((ProfileOrdersProtocol) -> Void)?
        func set(_ next: ((ProfileOrdersProtocol) -> Void)?) { lock.lock(); value = next; lock.unlock() }
        func run(_ request: ProfileOrdersProtocol) { lock.lock(); let next = value; lock.unlock(); next?(request) }
    }
    static let handler = Handler()
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() { Self.handler.run(self) }
    override func stopLoading() {}
    func reply(_ body: [String: Any], status: Int = 200) {
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1", headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: try! JSONSerialization.data(withJSONObject: body))
        client?.urlProtocolDidFinishLoading(self)
    }
}

@MainActor
final class ProfileAndOrdersTests: XCTestCase {
    func testUnknownInstrumentOffersRebuildWithoutTechnicalDetails() {
        let failure = AppStore.orderEstimateFailure(BackendError.http(502,
            "TradeRejected: Проверка доступных лотов: Instrument not found"))
        XCTAssertTrue(failure.rebuild)
        XCTAssertTrue(failure.text.contains("Пересоздайте"))
        XCTAssertFalse(failure.text.contains("TradeRejected"))
        XCTAssertFalse(failure.text.contains("502"))
        XCTAssertFalse(failure.text.contains("Instrument not found"))
    }
    func testTransientEstimateFailureAllowsRetryWithFriendlyText() {
        let detail = "Не удалось проверить цену и доступное количество. Попробуйте ещё раз немного позже."
        let failure = AppStore.orderEstimateFailure(BackendError.http(502, detail))
        XCTAssertFalse(failure.rebuild)
        XCTAssertEqual(failure.text, detail)
        let internalFailure = AppStore.orderEstimateFailure(BackendError.http(502, "HTTPStatusError: internal URL"))
        XCTAssertFalse(internalFailure.text.contains("HTTPStatusError"))
    }
    private func store() -> AppStore {
        let store = AppStore()
        store.persistenceSubscriptions.removeAll()
        let config = URLSessionConfiguration.ephemeral; config.protocolClasses = [ProfileOrdersProtocol.self]
        store.backendSession = URLSession(configuration: config)
        store.be.enabled = true; store.be.baseURL = "https://profile-orders.example"; store.be.token = "test-token"
        store.accountUser = BUser(id: "profile-orders-test", username: "test")
        store.restoringSession = false; store.beState = .online("test"); store.beSelected = "account-one"
        return store
    }
    private func clean(_ store: AppStore) {
        let refresh = store.accountRefreshTask
        let notices = store.accountNoticesTask
        let session = store.backendSession
        store.sessionGeneration = UUID()
        store.cancelAccountRefreshes()
        addTeardownBlock {
            // Cancellation is cooperative. Wait for the readers before invalidating their session.
            _ = await refresh?.result
            await notices?.value
            session.invalidateAndCancel()
            ProfileOrdersProtocol.handler.set(nil)
        }
    }
    private func oldProfile() -> Decl {
        var d = Decl(); d.apply(.conservative); d.confirmed = true
        d.instructions = [DeclInstruction(id: "keep", text: "Не покупать девелоперов")]
        d.excluded_sectors = ["девелопмент"]
        return d
    }
    private func completeQuiz(_ store: AppStore) {
        store.quiz.risk = 4
        store.quiz.answers = ["goal": ["growth"], "horizon": ["60"], "age": ["24_40"], "knowledge": ["basic"],
            "savings": ["500_2m"], "income": ["100_300"], "expenses": ["lt30"], "obligations": ["none"],
            "coupons": ["payout"], "experience": ["bonds"]]
    }
    private func row(_ id: String = "order-one", status: String = "EXECUTION_REPORT_STATUS_PARTIALLYFILL") -> [String: Any] {
        ["id": id, "instrument": "ОФЗ 26241", "mode": "Лимитная", "status": status, "lots": "8", "executed": "1", "price": "7612.32"]
    }

    func testRetakeAndAbandonDoNotChangeCurrentProfile() {
        let store = store(); defer { clean(store) }
        let old = oldProfile(); store.decl = old
        store.startOnboarding(); completeQuiz(store)
        XCTAssertTrue(store.profileRetake)
        XCTAssertEqual(assessProfile(store.quiz).kind, .moderate_aggressive)
        XCTAssertEqual(store.decl, old)
        store.closeOnboarding(toCatalog: false)
        XCTAssertEqual(store.decl, old)
        XCTAssertEqual(store.profileName, "Консервативный")
    }

    func testRetakeWaitsForServerConfirmationAndUpdatesStatusAndRules() async throws {
        let store = store(); defer { clean(store) }
        let old = oldProfile(); store.decl = old; store.startOnboarding(); completeQuiz(store)
        var payload: [String: Any] = [:]
        var held: ProfileOrdersProtocol?
        let confirming = expectation(description: "Confirmation reached server")
        ProfileOrdersProtocol.handler.set { request in
            switch request.request.url!.path {
            case "/v1/declaration":
                XCTAssertEqual(request.request.httpMethod, "PUT")
                let stream = request.request.httpBodyStream!; stream.open(); defer { stream.close() }
                var bytes = [UInt8](repeating: 0, count: 16384); let length = stream.read(&bytes, maxLength: bytes.count)
                payload = try! JSONSerialization.jsonObject(with: Data(bytes.prefix(length))) as! [String: Any]
                request.reply([:])
            case "/v1/declaration/confirm": held = request; confirming.fulfill()
            case "/v1/agent/feed": request.reply(["events": []])
            default: XCTFail("Unexpected request: \(request.request.url!)"); request.reply([:])
            }
        }
        let task = Task { await store.profileConfirm() }
        await fulfillment(of: [confirming], timeout: 3)
        XCTAssertTrue(store.profileSaving)
        XCTAssertEqual(store.decl, old)
        XCTAssertTrue(store.onboarding)
        XCTAssertEqual(payload["profile_type"] as? String, "moderate_aggressive")
        XCTAssertEqual(payload["min_rating"] as? String, "A-")
        XCTAssertEqual(payload["horizon_months"] as? Int, 60)
        XCTAssertEqual(payload["excluded_sectors"] as? [String], ["девелопмент"])
        payload["confirmed"] = true
        held?.reply(["declaration": payload]); await task.value
        XCTAssertFalse(store.profileSaving)
        XCTAssertNil(store.profileSaveError)
        XCTAssertFalse(store.onboarding)
        XCTAssertEqual(store.profileName, "Умеренно агрессивный")
        XCTAssertEqual(store.decl?.confirmed, true)
        XCTAssertEqual(store.decl?.instructions?.first?.id, "keep")
        XCTAssertEqual(store.decl?.coupon_policy, "payout")
        XCTAssertEqual(store.declV, 1)
    }

    func testFailedSaveKeepsResultOpenAndDoesNotClaimNewProfile() async {
        let store = store(); defer { clean(store) }
        let old = oldProfile(); store.decl = old; store.startOnboarding(); completeQuiz(store)
        var requests = 0
        ProfileOrdersProtocol.handler.set { request in
            requests += 1; XCTAssertEqual(request.request.url!.path, "/v1/declaration")
            request.reply(["detail": "Профиль не сохранён"], status: 502)
        }
        await store.profileConfirm()
        XCTAssertEqual(requests, 1)
        XCTAssertEqual(store.decl, old)
        XCTAssertNotNil(store.profileSaveError)
        XCTAssertTrue(store.onboarding)
        XCTAssertFalse(store.profileSaving)
    }

    func testActiveOrdersCancelOnlyAfterExplicitCallAndRefreshAuthoritativeList() async throws {
        let store = store(); defer { clean(store) }
        let model = ActiveOrdersModel(); var cancelled = false; var posts = 0
        ProfileOrdersProtocol.handler.set { request in
            if request.request.httpMethod == "GET" {
                request.reply(["orders": cancelled ? [] : [self.row(), self.row("filled", status: "EXECUTION_REPORT_STATUS_FILL")]])
            } else {
                posts += 1
                XCTAssertEqual(request.request.url!.path, "/v1/orders/order-one/cancel")
                cancelled = true; request.reply(["state": ["orderId": "order-one"]])
            }
        }
        await model.load(store)
        XCTAssertEqual(posts, 0)
        XCTAssertEqual(model.rows.count, 1)
        let order = try XCTUnwrap(model.rows.first)
        await model.cancel(order, expectedContext: ActiveOrdersModel.context(store), store: store)
        XCTAssertEqual(posts, 1)
        XCTAssertTrue(model.rows.isEmpty)
        XCTAssertNil(model.error)
        XCTAssertNil(model.cancellingID)
    }

    func testOldAccountConfirmationCannotCancelOrderInNewAccount() async throws {
        let store = store(); defer { clean(store) }
        let model = ActiveOrdersModel(); var posts = 0
        ProfileOrdersProtocol.handler.set { request in
            if request.request.httpMethod == "GET" { request.reply(["orders": [self.row()]]) }
            else { posts += 1; request.reply(["state": [:]]) }
        }
        await model.load(store)
        let order = try XCTUnwrap(model.rows.first), oldContext = ActiveOrdersModel.context(store)
        store.beSelected = "account-two"; store.tradingGeneration = UUID()
        await model.load(store)
        await model.cancel(order, expectedContext: oldContext, store: store)
        XCTAssertEqual(posts, 0)
    }

    func testCancelFailureIsVisibleAndIsNeverAutomaticallyRetried() async throws {
        let store = store(); defer { clean(store) }
        let model = ActiveOrdersModel(); var posts = 0
        ProfileOrdersProtocol.handler.set { request in
            if request.request.httpMethod == "GET" { request.reply(["orders": [self.row()]]) }
            else { posts += 1; request.reply(["detail": "Заявка уже исполнена"], status: 409) }
        }
        await model.load(store)
        await model.cancel(try XCTUnwrap(model.rows.first), expectedContext: ActiveOrdersModel.context(store), store: store)
        XCTAssertEqual(posts, 1)
        XCTAssertNotNil(model.error)
        XCTAssertEqual(model.rows.count, 1)
        XCTAssertNil(model.cancellingID)
    }
    private func json(_ request: URLRequest) -> [String: Any] {
        var data = request.httpBody ?? Data()
        if data.isEmpty, let stream = request.httpBodyStream {
            stream.open(); defer { stream.close() }
            var buffer = [UInt8](repeating: 0, count: 4096)
            while case let count = stream.read(&buffer, maxLength: buffer.count), count > 0 { data.append(contentsOf: buffer[..<count]) }
        }
        return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
    }

    /// Отложенная заявка отменяется своим запросом, биржевая — своим; перепутать их нельзя.
    func testStopOrderIsCancelledThroughItsOwnEndpointExactlyOnce() async throws {
        let store = store(); defer { clean(store) }
        let model = ActiveOrdersModel(); var posts: [String] = [], confirmed = false, cancelled = false
        var stop = row("stop-1", status: "STOP_ORDER_STATUS_ACTIVE"); stop["kind"] = "stop"; stop["mode"] = "Стоп-лимит"
        ProfileOrdersProtocol.handler.set { request in
            if request.request.httpMethod == "GET" { request.reply(["orders": cancelled ? [self.row()] : [stop, self.row()]]) }
            else {
                posts.append(request.request.url!.path); confirmed = self.json(request.request)["confirm"] as? Bool ?? false
                cancelled = true; request.reply(["state": [:]])
            }
        }
        await model.load(store)
        let order = try XCTUnwrap(model.rows.first)
        await model.cancel(order, expectedContext: ActiveOrdersModel.context(store), store: store)
        XCTAssertEqual(posts, ["/v1/stop-orders/stop-1/cancel"])
        XCTAssertTrue(confirmed)
        XCTAssertEqual(model.rows.count, 1)
        XCTAssertEqual(model.notice, OrderInfo.cancelled(order))
    }

    func testReplaceSendsConfirmedLotsAndPriceOnceThenReloads() async throws {
        let store = store(); defer { clean(store) }
        let model = ActiveOrdersModel(); var posts = 0, gets = 0, body: [String: Any] = [:]
        ProfileOrdersProtocol.handler.set { request in
            if request.request.httpMethod == "GET" { gets += 1; request.reply(["orders": [self.row()]]) }
            else {
                posts += 1; XCTAssertEqual(request.request.url!.path, "/v1/orders/order-one/replace")
                body = self.json(request.request); request.reply(["state": ["orderId": "order-two"]])
            }
        }
        await model.load(store)
        await model.replace(try XCTUnwrap(model.rows.first), lots: 2, price: "96.63", priceType: "PRICE_TYPE_POINT",
                            expectedContext: ActiveOrdersModel.context(store), store: store)
        XCTAssertEqual(posts, 1)
        XCTAssertEqual(gets, 2)
        XCTAssertEqual(body["quantity"] as? Int, 2)
        XCTAssertEqual(body["price"] as? String, "96.63")
        XCTAssertEqual(body["price_type"] as? String, "PRICE_TYPE_POINT")
        XCTAssertEqual(body["confirm"] as? Bool, true)
        XCTAssertNotNil(model.notice)
    }

    func testReplaceFailureIsVisibleAndNeverRetried() async throws {
        let store = store(); defer { clean(store) }
        let model = ActiveOrdersModel(); var posts = 0
        ProfileOrdersProtocol.handler.set { request in
            if request.request.httpMethod == "GET" { request.reply(["orders": [self.row()]]) }
            else { posts += 1; request.reply(["detail": "Сбой"], status: 502) }
        }
        await model.load(store)
        await model.replace(try XCTUnwrap(model.rows.first), lots: 2, price: "96.63", priceType: "PRICE_TYPE_POINT",
                            expectedContext: ActiveOrdersModel.context(store), store: store)
        XCTAssertEqual(posts, 1)
        XCTAssertNotNil(model.error)
        XCTAssertNil(model.notice)
        XCTAssertNil(model.cancellingID)
    }

    private func taxes(_ withheld: Double, complete: Bool = true) throws -> [String: Any] {
        let url = try XCTUnwrap(Bundle.module.url(forResource: "v1", withExtension: "json", subdirectory: "Fixtures")
            ?? Bundle.module.url(forResource: "v1", withExtension: "json"))
        let root = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
        let cases = try XCTUnwrap(root["cases"] as? [[String: Any]])
        var body = try XCTUnwrap(cases.first { $0["id"] as? String == "GET /v1/accounts/{account_id}/taxes" }?["response"] as? [String: Any])
        body["withheld_rub"] = withheld
        if !complete { body["forecast_years"] = NSNull(); body["forecast_coupons_rub"] = NSNull() }
        return body
    }

    /// Портфель запрашивает налоги заранее, вкладка — потом: запрос к серверу один, ответ показывается сразу.
    func testTaxesArePrefetchedOnceAndShownImmediately() async throws {
        let store = store(); defer { clean(store) }
        let body = try taxes(130); var gets = 0
        ProfileOrdersProtocol.handler.set { request in
            gets += 1; XCTAssertEqual(request.request.url!.path, "/v1/accounts/account-one/taxes"); request.reply(body)
        }
        XCTAssertNil(store.rememberedTaxes)
        async let prefetch = store.loadTaxes()
        async let tab = store.loadTaxes()
        _ = try await (prefetch, tab)
        _ = try await store.loadTaxes()
        XCTAssertEqual(gets, 1)
        XCTAssertEqual(store.rememberedTaxes?.withheld_rub, 130)
        _ = try await store.loadTaxes(force: true)   // потянули вниз — запрос новый
        XCTAssertEqual(gets, 2)
    }

    func testTaxesAreForgottenAfterATradeAndForAnotherAccount() async throws {
        let store = store(); defer { clean(store) }
        var bodies = [try taxes(130), try taxes(200)], gets = 0
        ProfileOrdersProtocol.handler.set { request in gets += 1; request.reply(bodies.removeFirst()) }
        _ = try await store.loadTaxes()
        store.beSelected = "account-two"
        XCTAssertNil(store.rememberedTaxes)           // чужие налоги не показываем
        store.beSelected = "account-one"
        XCTAssertNotNil(store.rememberedTaxes)
        store.invalidatePortfolioReads()              // так делает каждая сделка
        XCTAssertNil(store.rememberedTaxes)
        let fresh = try await store.loadTaxes()
        XCTAssertEqual(fresh.withheld_rub, 200)
        XCTAssertEqual(gets, 2)
    }

    func testIncompleteTaxesAreNotRemembered() async throws {
        let store = store(); defer { clean(store) }
        var bodies = [try taxes(130), try taxes(140, complete: false), try taxes(150)]
        ProfileOrdersProtocol.handler.set { request in request.reply(bodies.removeFirst()) }
        _ = try await store.loadTaxes()
        let partial = try await store.loadTaxes(force: true)
        XCTAssertFalse(partial.isComplete)
        XCTAssertEqual(store.rememberedTaxes?.withheld_rub, 130)
        let fresh = try await store.loadTaxes()       // неполный ответ не лежит в памяти, запрос идёт снова
        XCTAssertEqual(fresh.withheld_rub, 150)
    }

    func testExpectedConflictsAndServerFailuresUseReadableMessages() {
        let stale = "Инвестиционный профиль изменился. Соберите и подтвердите новую корзину."
        XCTAssertEqual(BackendError.http(409, stale).localizedDescription, stale)
        XCTAssertEqual(BackendError.http(409, "<html>409 Conflict</html>").localizedDescription,
                       "Данные изменились. Обновите экран и повторите действие.")
        for status in [500, 502, 503, 504] {
            XCTAssertEqual(BackendError.http(status, "Traceback: соединение с https://private.local").localizedDescription,
                           "Сервис временно недоступен. Попробуйте немного позже.")
        }
    }
}
