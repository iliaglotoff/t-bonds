import XCTest
import Combine
@testable import BondAgentKit

private final class PreferencesURLProtocol: URLProtocol, @unchecked Sendable {
    final class Handlers: @unchecked Sendable {
        private let lock = NSLock()
        private var handler: ((PreferencesURLProtocol) -> Void)?
        func set(_ value: ((PreferencesURLProtocol) -> Void)?) { lock.lock(); handler = value; lock.unlock() }
        func run(_ request: PreferencesURLProtocol) { lock.lock(); let value = handler; lock.unlock(); value?(request) }
    }
    static let handlers = Handlers()
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() { Self.handlers.run(self) }
    override func stopLoading() {}
    func reply(_ body: [String: Any], status: Int = 200) {
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1", headerFields: ["Content-Type":"application/json"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: try! JSONSerialization.data(withJSONObject: body))
        client?.urlProtocolDidFinishLoading(self)
    }
    func fail() { client?.urlProtocol(self, didFailWithError: URLError(.networkConnectionLost)) }
    func cancel() { client?.urlProtocol(self, didFailWithError: URLError(.cancelled)) }
}

/// Пути запросов, которые дошли до подменённой сети.
private final class Paths: @unchecked Sendable {
    private let lock = NSLock()
    private var values: [String] = []
    func add(_ path: String) { lock.lock(); values.append(path); lock.unlock() }
    var all: [String] { lock.lock(); defer { lock.unlock() }; return values }
}

@MainActor
final class AgentPreferencesTests: XCTestCase {
    private func monitoringResponse(_ account: String = "account-one", environment: String = "sandbox",
                                    revision: Int = 0, settings: BMonitoringSettings = .init()) throws -> [String: Any] {
        ["account_id": account, "environment": environment, "revision": revision, "updated_at": 0,
         "settings": try JSONSerialization.jsonObject(with: JSONEncoder().encode(settings)),
         "activation_status": "draft", "background_active": false, "push_available": false,
         "confirmation_required": true, "autonomous_trading": false, "note": "Черновик"]
    }

    private func monitoringScope(_ store: AppStore, account: String = "account-one") -> MonitoringSettingsScope {
        MonitoringSettingsScope(session: store.sessionGeneration, trading: store.tradingGeneration,
                                accountID: account, environment: "sandbox")
    }

    func testMonitoringSettingsLoadEditSaveAndReload() async throws {
        let store = try store(); defer { clean(store) }
        let editor = MonitoringSettingsEditor()
        let initial = try monitoringResponse()
        var desired = BMonitoringSettings()
        desired.enabled = true; desired.push_enabled = true
        desired.schedule.timezone = "Asia/Vladivostok"
        let saved = try monitoringResponse(revision: 1, settings: desired)
        var writes = 0
        PreferencesURLProtocol.handlers.set { request in
            XCTAssertEqual(request.request.url?.path, "/v1/accounts/account-one/monitoring-settings")
            XCTAssertEqual(request.request.url?.query, "environment=sandbox")
            XCTAssertEqual(request.request.value(forHTTPHeaderField: "Authorization"), "Bearer synthetic-token")
            if request.request.httpMethod == "PUT" { writes += 1; request.reply(saved) }
            else { XCTAssertEqual(request.request.httpMethod, "GET"); request.reply(writes == 0 ? initial : saved) }
        }
        XCTAssertFalse(editor.canSave)
        await editor.load(scope: monitoringScope(store), store: store)
        XCTAssertNil(editor.error); XCTAssertFalse(editor.dirty)
        editor.draft = desired
        XCTAssertTrue(editor.canSave)
        await editor.save(store: store)
        XCTAssertEqual(writes, 1); XCTAssertFalse(editor.dirty)
        XCTAssertEqual(editor.loaded?.revision, 1); XCTAssertNotNil(editor.notice)
        await editor.load(scope: monitoringScope(store), store: store)
        XCTAssertEqual(editor.draft, desired)
        XCTAssertFalse(editor.loaded?.background_active ?? true)
    }

    func testMonitoringConflictRetainsDraftAndRequiresExplicitReload() async throws {
        let store = try store(); defer { clean(store) }
        let editor = MonitoringSettingsEditor(), initial = try monitoringResponse()
        var writes = 0
        PreferencesURLProtocol.handlers.set { request in
            if request.request.httpMethod == "PUT" {
                writes += 1; request.reply(["detail":"Changed on another device"], status: 409)
            } else { request.reply(initial) }
        }
        await editor.load(scope: monitoringScope(store), store: store)
        editor.draft.enabled = true
        await editor.save(store: store)
        XCTAssertTrue(editor.draft.enabled); XCTAssertTrue(editor.needsReload)
        XCTAssertFalse(editor.canSave); XCTAssertNotNil(editor.error)
        await editor.save(store: store)
        XCTAssertEqual(writes, 1)
        await editor.load(scope: monitoringScope(store), store: store)
        XCTAssertFalse(editor.needsReload); XCTAssertFalse(editor.draft.enabled)
    }

    func testLostMonitoringSaveResponseIsNotRetried() async throws {
        let store = try store(); defer { clean(store) }
        let editor = MonitoringSettingsEditor(), initial = try monitoringResponse()
        var writes = 0
        PreferencesURLProtocol.handlers.set { request in
            if request.request.httpMethod == "PUT" { writes += 1; request.fail() }
            else { request.reply(initial) }
        }
        await editor.load(scope: monitoringScope(store), store: store)
        editor.draft.enabled = true
        await editor.save(store: store)
        XCTAssertTrue(editor.needsReload); XCTAssertTrue(editor.draft.enabled)
        await editor.save(store: store)
        XCTAssertEqual(writes, 1)
    }

    func testMonitoringOldServerDoesNotExposeEditableDefaults() async throws {
        let store = try store(); defer { clean(store) }
        PreferencesURLProtocol.handlers.set { $0.reply(["detail":"Not found"], status: 404) }
        let editor = MonitoringSettingsEditor()
        await editor.load(scope: monitoringScope(store), store: store)
        XCTAssertNil(editor.loaded); XCTAssertFalse(editor.canSave)
        XCTAssertTrue(editor.error?.contains("новая версия сервера") == true)
    }

    func testLateMonitoringResponseCannotOverwriteAnotherAccount() async throws {
        let store = try store(); defer { clean(store) }
        let editor = MonitoringSettingsEditor()
        let first = try monitoringResponse(), second = try monitoringResponse("account-two")
        var held: PreferencesURLProtocol?
        let started = expectation(description: "First account started")
        PreferencesURLProtocol.handlers.set { request in
            if request.request.url?.path.contains("account-one") == true { held = request; started.fulfill() }
            else { request.reply(second) }
        }
        let old = Task { await editor.load(scope: monitoringScope(store), store: store) }
        await fulfillment(of: [started], timeout: 3)
        await editor.load(scope: monitoringScope(store, account: "account-two"), store: store)
        held?.reply(first); await old.value
        XCTAssertEqual(editor.loaded?.account_id, "account-two")
        XCTAssertEqual(editor.scope?.accountID, "account-two")
    }

    func testMonitoringResponseAfterSessionChangeIsDiscarded() async throws {
        let store = try store(); defer { clean(store) }
        let editor = MonitoringSettingsEditor(), initial = try monitoringResponse()
        var held: PreferencesURLProtocol?
        let started = expectation(description: "Settings request started")
        PreferencesURLProtocol.handlers.set { request in held = request; started.fulfill() }
        let pending = Task { await editor.load(scope: monitoringScope(store), store: store) }
        await fulfillment(of: [started], timeout: 3)
        store.sessionGeneration = UUID()
        held?.reply(initial); await pending.value
        XCTAssertNil(editor.loaded); XCTAssertFalse(editor.canSave)
    }

    func testMonitoringRejectsWrongAccountResponse() async throws {
        let store = try store(); defer { clean(store) }
        let wrong = try monitoringResponse("someone-else")
        PreferencesURLProtocol.handlers.set { $0.reply(wrong) }
        let editor = MonitoringSettingsEditor()
        await editor.load(scope: monitoringScope(store), store: store)
        XCTAssertNil(editor.loaded); XCTAssertFalse(editor.canSave); XCTAssertNotNil(editor.error)
    }

    func testMonitoringValidationAndPayloadDoNotGrantTrading() throws {
        var settings = BMonitoringSettings()
        XCTAssertNil(settings.validationMessage)
        settings.schedule.quiet_start = "08:00"
        XCTAssertNotNil(settings.validationMessage)
        settings.schedule.quiet_hours_enabled = false
        XCTAssertNil(settings.validationMessage)
        settings.permissions.prepare_proposals = true
        XCTAssertNotNil(settings.validationMessage)
        settings.permissions.analyze = true
        XCTAssertNil(settings.validationMessage)
        let encoded = try JSONEncoder().encode(BMonitoringSettingsUpdate(revision: 3, settings: settings))
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: encoded) as? [String: Any])
        XCTAssertEqual(json["revision"] as? Int, 3)
        let payload = try XCTUnwrap(json["settings"] as? [String: Any])
        XCTAssertNil(payload["autonomous_trading"])
        XCTAssertNil(payload["confirmation_required"])
    }

    // MARK: лента «Мониторинга»: сбой чтения виден клиенту и лечится повтором

    private let feed: [String: Any] = ["events": [["id": "e1", "created_at": "2026-12-01T06:40:00Z", "kind": "credit_radar",
        "title": "Селигдар — рынок видит больший риск", "text": "Текст", "status": "info", "instruments": [], "actions": [],
        "total_sell_rub": 0, "total_buy_rub": 0]], "checked_at": "2026-12-01T06:45:00Z", "new_count": 0]

    func testAFailedFeedReadIsShownAndClearedByARetry() async throws {
        let store = try store(); defer { clean(store) }
        store.beSelected = "account-one"
        PreferencesURLProtocol.handlers.set { $0.fail() }
        await store.beLoadFeed()
        XCTAssertFalse(store.beFeedLoaded)
        XCTAssertNotNil(store.beFeedError)                    // причина остаётся на экране вместо вечной загрузки

        let feed = feed
        PreferencesURLProtocol.handlers.set { $0.reply(feed) }
        await store.beLoadFeed(reconnect: true)
        XCTAssertTrue(store.beFeedLoaded)
        XCTAssertNil(store.beFeedError)
        XCTAssertEqual(store.beFeed.map(\.id), ["e1"])

        // Лента уже на экране: следующий сбой её не прячет и ошибку не показывает.
        PreferencesURLProtocol.handlers.set { $0.fail() }
        await store.beLoadFeed()
        XCTAssertNil(store.beFeedError)
        XCTAssertEqual(store.beFeed.count, 1)
        let checked = await store.beCheckAgent()
        XCTAssertFalse(checked)                               // а неудачная проверка по запросу сообщает о себе
    }

    func testFeedWithoutAConnectionNamesTheReasonAndRetryReconnectsFirst() async throws {
        let store = try store(); defer { clean(store) }
        store.beSelected = "account-one"
        store.beState = .offline("Превышен лимит времени на запрос.")
        let paths = Paths()
        PreferencesURLProtocol.handlers.set { request in paths.add(request.request.url?.path ?? ""); request.fail() }

        await store.beLoadFeed()                              // экран открылся без связи: запросов нет, причина есть
        XCTAssertEqual(paths.all, [])
        XCTAssertEqual(store.beFeedError, "Превышен лимит времени на запрос.")

        await store.beLoadFeed(reconnect: true)               // «Повторить» сначала восстанавливает связь
        XCTAssertEqual(paths.all.first, "/v1/auth/me")
        XCTAssertFalse(paths.all.contains("/v1/agent/feed"))  // связи по-прежнему нет: ленту не запрашиваем
        XCTAssertFalse(store.beFeedLoaded)
        XCTAssertNotNil(store.beFeedError)
    }

    func testFeedWithoutAnAccountSaysSo() async throws {
        let store = try store(); defer { clean(store) }
        store.beSelected = nil
        await store.beLoadFeed()
        XCTAssertEqual(store.beFeedError, "Сначала откройте счёт в настройках.")
    }

    private let model: [String: Any] = ["selected":"openai/gpt-4o-mini", "options":[
        ["id":"openai/gpt-4o-mini", "paid":true], ["id":"openai/gpt-oss-20b:free", "paid":false]], "fallback":[]]
    private func mode(_ selected: String, enabled: Bool = true) -> [String: Any] {
        ["selected":selected, "options":[["id":"sandbox", "label":"Песочница", "enabled":true, "reason":""],
            ["id":"production", "label":"Реальный счёт", "enabled":enabled, "reason":enabled ? "" : "Нет доступа"]],
         "production_trading":false, "max_trade_amount_rub":10000, "confirmation_required":true]
    }
    private func decode<T: Decodable>(_ type: T.Type, _ data: [String: Any]) throws -> T {
        try JSONDecoder().decode(type, from: JSONSerialization.data(withJSONObject: data))
    }
    private func store(enabled: Bool = true) throws -> AppStore {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [PreferencesURLProtocol.self]
        let store = AppStore()
        store.persistenceSubscriptions.removeAll() // isolated synthetic account
        store.backendSession = URLSession(configuration: configuration)
        store.be.baseURL = "https://preferences.example"
        store.be.token = "synthetic-token"
        store.accountUser = BUser(id: "preferences-test", username: "contract")
        store.beState = .online("contract"); store.restoringSession = false
        store.beModel = try decode(BModelInfo.self, model)
        store.beTradingMode = try decode(BTradingMode.self, mode("sandbox", enabled: enabled))
        return store
    }
    private func clean(_ store: AppStore) {
        store.cancelAccountRefreshes()
        store.backendSession.invalidateAndCancel(); PreferencesURLProtocol.handlers.set(nil)
    }

    func testConstructorRangeRequiresSameAmountAndSurvivesOnlyUntilMutation() throws {
        let store = try store()
        defer { clean(store) }
        store.decl = Decl()
        let months = PortfolioConstructor.term(store.obChoice, horizon: store.decl!.horizon_months)
        store.obRange = try decode(BConstructorRange.self, ["horizon_months": months, "term_months": months])
        store.obRangeKey = .init(profile: store.constructorProfile, months: months, amount: 9985)
        XCTAssertNotNil(store.constructorRange(amount: 9985))
        XCTAssertNil(store.constructorRange(amount: 8000))
        store.invalidatePortfolioReads()
        XCTAssertNil(store.constructorRange(amount: 9985))
    }

    func testEditedProposalSavesConfirmsAndBuildsOnce() async throws {
        let store = try store()
        defer { clean(store) }
        store.be.enabled = true
        store.obPath = [.proposal, .rules]
        store.draft.amount_rub = 9985
        store.draft.horizon_months = 12
        let paths = Paths()
        PreferencesURLProtocol.handlers.set { request in
            let path = request.request.url!.path
            paths.add((request.request.httpMethod ?? "") + " " + path)
            request.reply(path == "/v1/portfolio/build" ? ["reply": "Готово", "cash": 9985] : [:])
        }
        store.rulesOk()
        store.rulesOk()  // a second tap before the response
        for _ in 0..<200 where store.busy { try await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertFalse(store.busy)
        XCTAssertEqual(store.obBuildNote, "Готово")
        XCTAssertEqual(paths.all, ["PUT /v1/declaration", "POST /v1/declaration/confirm", "POST /v1/portfolio/build"])
    }

    func testAccountLoadingDoesNotWaitForChatHistoryAfterUnlock() async throws {
        let store = try store()
        defer { store.persistenceTask?.cancel(); clean(store) }
        store.be.enabled = true
        var heldHistory: PreferencesURLProtocol?
        let historyStarted = expectation(description: "History request")
        let accountsStarted = expectation(description: "Accounts requested before history returns")
        var sessionChecks = 0
        PreferencesURLProtocol.handlers.set { request in
            switch request.request.url?.path {
            case "/v1/chat/history":
                heldHistory = request
                historyStarted.fulfill()
            case "/v1/state": request.reply(["state": NSNull(), "revision": 0])
            case "/v1/auth/me":
                sessionChecks += 1
                request.reply(["user": ["id": "preferences-test", "username": "contract"]])
            case "/v1/accounts":
                accountsStarted.fulfill()
                request.reply(["selected": NSNull(), "accounts": []])
            case "/v1/trading-mode": request.reply(self.mode("sandbox"))
            case "/v1/model": request.reply(self.model)
            case "/v1/chat/suggestion": request.reply(["suggestion": ""])
            default: request.fail()
            }
        }
        store.startSessionSync()
        await fulfillment(of: [historyStarted, accountsStarted], timeout: 3)
        heldHistory?.reply(["messages": [], "context": [], "revision": 0])
        await store.sessionSyncTask?.value
        XCTAssertEqual(sessionChecks, 1)
        XCTAssertTrue(store.beLoaded)
    }

    func testAccountRefreshesShareReadsAndDoNotWaitForCouponReminders() async throws {
        let store = try store(); defer { clean(store) }
        var heldAccounts: PreferencesURLProtocol?
        var heldPortfolio: PreferencesURLProtocol?
        var heldReminder: PreferencesURLProtocol?
        var accountReads = 0
        let accountsStarted = expectation(description: "One shared account request")
        let overviewStarted = expectation(description: "Overview starts before portfolio completes")
        let portfolioStarted = expectation(description: "Portfolio starts")
        let reminderStarted = expectation(description: "Reminder continues independently")
        PreferencesURLProtocol.handlers.set { request in
            switch request.request.url?.path {
            case "/v1/accounts":
                accountReads += 1; heldAccounts = request; accountsStarted.fulfill()
            case "/v1/accounts/account/portfolio":
                heldPortfolio = request; portfolioStarted.fulfill()
            case "/v1/accounts/account/overview":
                overviewStarted.fulfill(); request.reply(["account_id":"account", "total":123])
            case "/v1/declaration": request.reply(["declaration":NSNull()])
            case "/v1/order": request.reply(["order":NSNull()])
            case "/v1/agent/feed": request.reply(["events":[]])
            case "/v1/portfolio/reminders": heldReminder = request; reminderStarted.fulfill()
            default: XCTFail("Unexpected request"); request.fail()
            }
        }
        let first = Task { try await store.beRefresh() }
        await fulfillment(of: [accountsStarted], timeout: 3)
        let second = Task { try await store.beRefresh() }
        await Task.yield()
        heldAccounts?.reply(["selected":"account", "accounts":[["id":"account", "name":"Счёт", "balance":123]]])
        await fulfillment(of: [overviewStarted, portfolioStarted], timeout: 3)
        heldPortfolio?.reply(["account_id":"account", "total":123, "bonds":0,
                              "currencies":123, "expected_yield":0, "positions":[]])
        try await first.value
        try await second.value
        await fulfillment(of: [reminderStarted], timeout: 3)
        XCTAssertEqual(accountReads, 1)
        XCTAssertEqual(store.bePortfolio?.total, 123)
        XCTAssertNotNil(store.accountNoticesTask)
        heldReminder?.reply(["reminders":[]])
        await store.accountNoticesTask?.value
    }

    func testMainAndPortfolioScreenShareOneInFlightOverview() async throws {
        let store = try store(); defer { clean(store) }
        store.beSelected = "account"
        var held: PreferencesURLProtocol?
        var reads = 0
        let started = expectation(description: "One overview request")
        PreferencesURLProtocol.handlers.set { request in
            reads += 1; held = request; started.fulfill()
        }
        let home = Task { await store.beRefreshOverview() }
        await fulfillment(of: [started], timeout: 3)
        let screen = Task { try await store.beLoadOverview("month") }
        await Task.yield()
        held?.reply(["account_id":"account", "total":123])
        await home.value
        let overview = try await screen.value
        XCTAssertEqual(reads, 1)
        XCTAssertEqual(overview?.total, 123)
    }

    func testOverviewReopenForceMutationAndAccountScope() async throws {
        let store = try store(); defer { clean(store) }
        store.beSelected = "account"
        var requests = 0
        PreferencesURLProtocol.handlers.set { request in
            requests += 1
            request.reply(["total":requests, "period":"month"])
        }
        var values: [Double?] = []
        for force in [false, false, true] {
            values.append(try await store.beLoadOverview("month", force: force)?.total)
        }
        store.invalidatePortfolioReads()
        values.append(try await store.beLoadOverview("month")?.total)
        store.beSelected = "second"
        values.append(try await store.beLoadOverview("month")?.total)
        store.tradingGeneration = UUID()
        values.append(try await store.beLoadOverview("month")?.total)
        store.sessionGeneration = UUID()
        values.append(try await store.beLoadOverview("month")?.total)
        XCTAssertEqual(values, [1, 1, 2, 3, 4, 5, 6])
        store.tradingModeUncertain = true
        do { _ = try await store.beLoadOverview("month"); XCTFail("Uncertain mode reused private data") }
        catch BackendError.http(409, _) {}
        XCTAssertEqual(requests, 6)
    }

    func testForcedRefreshDoesNotReuseAReadStartedBeforeMutation() async throws {
        let store = try store(); defer { clean(store) }
        var reads = 0
        let started = expectation(description: "Old read started")
        PreferencesURLProtocol.handlers.set { request in
            switch request.request.url?.path {
            case "/v1/accounts":
                reads += 1
                if reads == 1 { started.fulfill() }
                else { request.reply(["selected":NSNull(), "accounts":[]]) }
            case "/v1/declaration": request.reply(["declaration":NSNull()])
            case "/v1/order": request.reply(["order":NSNull()])
            default: request.fail()
            }
        }
        let previous = Task { try await store.beRefresh() }
        await fulfillment(of: [started], timeout: 3)
        try await store.beRefresh(force: true)
        do { try await previous.value; XCTFail("Old read must be cancelled") } catch {}
        XCTAssertEqual(reads, 2)
        XCTAssertNil(store.bePortfolio)
    }

    func testAccountRefreshJoinsOverviewAlreadyStartedByPortfolioScreen() async throws {
        let store = try store(); defer { clean(store) }
        store.beSelected = "account"
        var overviews: [PreferencesURLProtocol] = []
        let overviewStarted = expectation(description: "Screen overview started")
        let portfolioStarted = expectation(description: "Account refresh is underway")
        PreferencesURLProtocol.handlers.set { request in
            switch request.request.url?.path {
            case "/v1/accounts/account/overview":
                overviews.append(request)
                if overviews.count == 1 { overviewStarted.fulfill() }
                else { request.reply(["account_id":"account", "total":123]) }
            case "/v1/accounts": request.reply(["selected":"account", "accounts":[]])
            case "/v1/accounts/account/portfolio":
                portfolioStarted.fulfill()
                request.reply(["account_id":"account", "total":123, "bonds":0,
                               "currencies":123, "expected_yield":0, "positions":[]])
            case "/v1/declaration": request.reply(["declaration":NSNull()])
            case "/v1/order": request.reply(["order":NSNull()])
            case "/v1/portfolio/reminders": request.reply(["reminders":[]])
            default: request.fail()
            }
        }
        let screen = Task { try await store.beLoadOverview("month") }
        await fulfillment(of: [overviewStarted], timeout: 3)
        let refresh = Task { try await store.beRefresh() }
        await fulfillment(of: [portfolioStarted], timeout: 3)
        overviews.first?.reply(["account_id":"account", "total":123])
        _ = try await screen.value
        try await refresh.value
        XCTAssertEqual(overviews.count, 1)
        await store.accountNoticesTask?.value
    }

    func testModelSelectionUsesServerAndKeepsSelectionOnFailure() async throws {
        let store = try store(); defer { clean(store) }
        var count = 0
        PreferencesURLProtocol.handlers.set { request in
            XCTAssertEqual(request.request.httpMethod, "PUT")
            XCTAssertEqual(request.request.url?.path, "/v1/model")
            count += 1
            if count == 1 {
                var result = self.model; result["selected"] = "openai/gpt-oss-20b:free"
                request.reply(result)
            } else { request.reply(["detail":"Недоступно"], status: 502) }
        }
        await store.beChooseModel("openai/gpt-oss-20b:free")
        XCTAssertEqual(store.beModel?.selected, "openai/gpt-oss-20b:free")
        await store.beChooseModel("openai/gpt-4o-mini")
        XCTAssertEqual(count, 2) // no automatic retry of the mutation
        XCTAssertEqual(store.beModel?.selected, "openai/gpt-oss-20b:free")
        XCTAssertNotNil(store.beModelPreferencesError)
        XCTAssertTrue(store.beModel?.options.first?.paid == true)
        XCTAssertFalse(store.bePreferencesBusy)
    }

    func testModelRefreshDoesNotFetchTradingSettingsOrBlockCachedSelection() async throws {
        let store = try store(); defer { clean(store) }
        store.bePreferencesLoading = true // unrelated slow trading settings request
        PreferencesURLProtocol.handlers.set { request in
            XCTAssertEqual(request.request.url?.path, "/v1/model")
            XCTAssertEqual(request.request.httpMethod, "GET")
            XCTAssertEqual(request.request.timeoutInterval, 8)
            request.reply(self.model)
        }
        await store.beLoadModelPreferences()
        XCTAssertTrue(store.canChangeModelPreferences)
        XCTAssertFalse(store.canChangeAgentPreferences)
        XCTAssertFalse(store.beModelPreferencesLoading)
        XCTAssertNil(store.beModelPreferencesError)
    }

    func testLateModelRefreshCannotOverwriteNewSelection() async throws {
        let store = try store(); defer { clean(store) }
        var held: PreferencesURLProtocol?
        let started = expectation(description: "Model read started")
        PreferencesURLProtocol.handlers.set { request in
            XCTAssertEqual(request.request.url?.path, "/v1/model")
            if request.request.httpMethod == "GET" { held = request; started.fulfill() }
            else {
                XCTAssertEqual(request.request.timeoutInterval, 10)
                var result = self.model; result["selected"] = "openai/gpt-oss-20b:free"
                request.reply(result)
            }
        }
        let refresh = Task { await store.beLoadModelPreferences() }
        await fulfillment(of: [started], timeout: 3)
        XCTAssertTrue(store.beModelPreferencesLoading)
        XCTAssertTrue(store.canChangeModelPreferences)
        await store.beChooseModel("openai/gpt-oss-20b:free")
        held?.reply(model)
        await refresh.value
        XCTAssertEqual(store.beModel?.selected, "openai/gpt-oss-20b:free")
        XCTAssertFalse(store.beModelPreferencesLoading)
    }

    func testFailedRefreshPreservesCachedChoicesAndAllowsRetryOrSelection() async throws {
        let store = try store(); defer { clean(store) }
        PreferencesURLProtocol.handlers.set { request in request.fail() }
        await store.beLoadModelPreferences()
        XCTAssertFalse(store.beModelPreferencesLoading)
        XCTAssertEqual(store.beModel?.selected, "openai/gpt-4o-mini")
        XCTAssertTrue(store.canChangeModelPreferences)
        XCTAssertNotNil(store.beModelPreferencesError)
        PreferencesURLProtocol.handlers.set { request in request.reply(self.model) }
        await store.beLoadModelPreferences()
        XCTAssertNil(store.beModelPreferencesError)
    }

    func testUnavailableProductionAndBusyChatNeverSwitchMode() async throws {
        let store = try store(enabled: false); defer { clean(store) }
        PreferencesURLProtocol.handlers.set { _ in XCTFail("Unavailable mode must not issue a request") }
        await store.beChooseTradingMode("production")
        XCTAssertEqual(store.beTradingMode?.selected, "sandbox")
        store.beTradingMode = try decode(BTradingMode.self, mode("sandbox"))
        store.beBusy = true
        await store.beChooseTradingMode("production")
        XCTAssertEqual(store.beTradingMode?.selected, "sandbox")
    }

    func testLostModeResponseIsReconciledWithoutReplayingPUT() async throws {
        let store = try store(); defer { clean(store) }
        store.beSelected = "old-sandbox"
        store.chat = [ChatMsg(me: true, text: "История сохраняется")]
        var writes = 0
        PreferencesURLProtocol.handlers.set { request in
            switch request.request.url?.path {
            case "/v1/trading-mode":
                if request.request.httpMethod == "PUT" { writes += 1; request.fail() }
                else { request.reply(self.mode("production")) }
            case "/v1/model": request.reply(self.model)
            case "/v1/accounts": request.reply(["selected":NSNull(), "accounts":[]])
            case "/v1/declaration": request.reply(["declaration":NSNull()])
            case "/v1/order": request.reply(["order":NSNull()])
            case "/v1/portfolio/reminders": request.reply(["reminders":[]])
            default: XCTFail("Unexpected request: \(request.request.url?.path ?? "")"); request.fail()
            }
        }
        await store.beChooseTradingMode("production")
        XCTAssertEqual(writes, 1)
        XCTAssertEqual(store.beTradingMode?.selected, "production")
        XCTAssertFalse(store.tradingModeUncertain)
        XCTAssertNil(store.beSelected)
        XCTAssertEqual(store.chat.first?.text, "История сохраняется")
        XCTAssertNotNil(store.bePreferencesError)
    }

    func testConfirmedModeStopsSavingIndicatorBeforeAccountRefreshCompletes() async throws {
        let store = try store(); defer { clean(store) }
        var heldAccounts: PreferencesURLProtocol?
        let accountsStarted = expectation(description: "Account refresh started")
        PreferencesURLProtocol.handlers.set { request in
            switch request.request.url?.path {
            case "/v1/trading-mode": request.reply(self.mode("production"))
            case "/v1/accounts": heldAccounts = request; accountsStarted.fulfill()
            case "/v1/declaration": request.reply(["declaration":NSNull()])
            case "/v1/order": request.reply(["order":NSNull()])
            case "/v1/portfolio/reminders": request.reply(["reminders":[]])
            default: request.fail()
            }
        }

        let selection = Task { await store.beChooseTradingMode("production") }
        await fulfillment(of: [accountsStarted], timeout: 3)
        XCTAssertEqual(store.beTradingMode?.selected, "production")
        XCTAssertFalse(store.bePreferencesBusy)

        heldAccounts?.reply(["selected":NSNull(), "accounts":[]])
        await selection.value
        XCTAssertEqual(store.beTradingMode?.selected, "production")
        XCTAssertFalse(store.bePreferencesBusy)
    }

    func testCancelledAccountRefreshIsNotShownAsTInvestFailure() async throws {
        let store = try store(); defer { clean(store) }
        PreferencesURLProtocol.handlers.set { request in
            switch request.request.url?.path {
            case "/v1/health": request.reply(["ok":true, "sandbox":true, "model":"openai/gpt-4o-mini"])
            case "/v1/auth/me": request.reply(["user":["id":"preferences-test", "username":"contract"]])
            case "/v1/model": request.reply(self.model)
            case "/v1/trading-mode": request.reply(self.mode("sandbox"))
            case "/v1/chat/suggestion": request.reply(["suggestion":"Следующий вопрос"])
            case "/v1/accounts": request.cancel()
            default: XCTFail("Unexpected request: \(request.request.url?.path ?? "")"); request.fail()
            }
        }

        await store.beConnect()

        XCTAssertTrue(store.beOnline)
        XCTAssertNil(store.beAccountsError)
        XCTAssertFalse(store.beLoaded)
    }

    func testCancelledRefreshAfterModeSwitchDoesNotCreateAccountError() async throws {
        let store = try store(); defer { clean(store) }
        PreferencesURLProtocol.handlers.set { request in
            switch request.request.url?.path {
            case "/v1/trading-mode": request.reply(self.mode("production"))
            case "/v1/accounts": request.cancel()
            default: XCTFail("Unexpected request: \(request.request.url?.path ?? "")"); request.fail()
            }
        }

        await store.beChooseTradingMode("production")

        XCTAssertEqual(store.beTradingMode?.selected, "production")
        XCTAssertNil(store.beAccountsError)
        XCTAssertNil(store.bePreferencesError)
        XCTAssertFalse(store.bePreferencesBusy)
    }

    func testUnknownModeBlocksAccountRequestsUntilReconciled() async throws {
        let store = try store(); defer { clean(store) }
        var writes = 0
        PreferencesURLProtocol.handlers.set { request in
            if request.request.httpMethod == "PUT" { writes += 1 }
            if request.request.url?.path == "/v1/model" { request.reply(self.model) }
            else { request.fail() }
        }
        await store.beChooseTradingMode("production")
        XCTAssertEqual(writes, 1)
        XCTAssertNil(store.beTradingMode)
        XCTAssertTrue(store.tradingModeUncertain)
        PreferencesURLProtocol.handlers.set { _ in XCTFail("Unknown mode must block account requests") }
        do { try await store.beRefresh(); XCTFail("Expected an error") }
        catch { XCTAssertNotNil(store.accountUser) }
    }

    func testConnectedPortfolioNeverAddsDemoBrokerEvenWhenOffline() throws {
        let store = try store(); defer { clean(store) }
        store.acc = nil; store.be.enabled = true
        store.beSelected = "real-test"
        store.beAccounts = [BAccount(id: "real-test", name: "Реальный счёт", balance: 0)]
        store.beTradingMode = try decode(BTradingMode.self, mode("production"))
        store.bePortfolio = try decode(BPortfolio.self, ["account_id":"real-test", "total":19,
            "bonds":0, "currencies":19, "expected_yield":0, "positions":[]])
        XCTAssertTrue(store.usesServerAccount)
        XCTAssertEqual(store.homePortfolioTotal(demoBroker: 250000), 19)
        XCTAssertEqual(store.tradingAccountTotal, 19)
        XCTAssertNil(store.connectedAccountGain)
        XCTAssertFalse(store.canFundTradingAccount)
        store.beState = .offline("Нет сети")
        XCTAssertEqual(store.homePortfolioTotal(demoBroker: 250000), 19)
        store.be.enabled = false // disabling a connection does not turn an authenticated session into a demo
        XCTAssertTrue(store.usesServerAccount)
        XCTAssertEqual(store.homePortfolioTotal(demoBroker: 250000), 19)
    }

    func testMissingFailedAndMismatchedPortfolioNeverAppearAsZeroOrDemoMoney() throws {
        let store = try store(); defer { clean(store) }
        store.beSelected = "real-test"
        store.beAccounts = [BAccount(id: "real-test", name: "Реальный счёт", balance: 0)]
        store.bePortfolioError = "Нет ответа"
        XCTAssertNil(store.homePortfolioTotal(demoBroker: 250000))
        store.bePortfolio = try decode(BPortfolio.self, ["account_id":"old-sandbox", "total":900000,
            "bonds":0, "currencies":900000, "expected_yield":0, "positions":[]])
        store.beOverview = try decode(BOverview.self, ["account_id":"old-sandbox", "total":900000])
        XCTAssertNil(store.homePortfolioTotal(demoBroker: 250000))
        store.beOverview = try decode(BOverview.self, ["account_id":"real-test", "total":0])
        XCTAssertEqual(store.homePortfolioTotal(demoBroker: 250000), 0) // a successful empty account is distinct
        store.tradingModeUncertain = true
        XCTAssertNil(store.homePortfolioTotal(demoBroker: 250000))
    }

    func testHomeWaitsForOverviewInsteadOfPresentingIntermediatePositions() throws {
        let store = try store(); defer { clean(store) }
        store.beSelected = "real-test"
        store.bePortfolio = try decode(BPortfolio.self, ["account_id":"real-test", "total":19,
            "bonds":0, "currencies":19, "expected_yield":0, "positions":[]])
        store.beState = .unknown
        XCTAssertTrue(store.isLoadingHomeAccount)
        store.beState = .connecting
        XCTAssertTrue(store.isLoadingHomeAccount)
        store.beState = .online("contract"); store.beLoaded = true
        XCTAssertFalse(store.isLoadingHomeAccount) // no accounts
        store.beAccounts = [BAccount(id: "real-test", name: "Счёт", balance: 19)]
        XCTAssertTrue(store.isLoadingHomeAccount)
        store.beOverview = try decode(BOverview.self, ["account_id":"real-test", "total":20])
        XCTAssertFalse(store.isLoadingHomeAccount)
        store.beOverview = nil; store.beOverviewFailed = true
        XCTAssertFalse(store.isLoadingHomeAccount) // legacy portfolio fallback
        store.bePortfolio = nil; store.bePortfolioError = "Ошибка сети"
        XCTAssertFalse(store.isLoadingHomeAccount) // allow retry
        store.beState = .offline("Нет сети")
        XCTAssertFalse(store.isLoadingHomeAccount)
    }

    func testPortfolioFailureDoesNotEraseLastSuccessfulPortfolio() async throws {
        let store = try store(); defer { clean(store) }
        store.beSelected = "real-test"
        store.bePortfolio = try decode(BPortfolio.self, ["account_id":"real-test", "total":19,
            "bonds":0, "currencies":19, "expected_yield":0, "positions":[]])
        PreferencesURLProtocol.handlers.set { request in
            switch request.request.url?.path {
            case "/v1/accounts": request.reply(["selected":"real-test", "accounts":[["id":"real-test", "name":"Счёт", "balance":0]], "max_pay_in":0])
            case "/v1/accounts/real-test/portfolio", "/v1/accounts/real-test/overview": request.reply(["detail":"Нет ответа"], status:502)
            case "/v1/declaration": request.reply(["declaration":NSNull()])
            case "/v1/order": request.reply(["order":NSNull()])
            case "/v1/portfolio/reminders": request.reply(["reminders":[]])
            default: request.reply(["feed":[]])
            }
        }
        await store.refreshTradingAccount()
        XCTAssertEqual(store.homePortfolioTotal(demoBroker:250000), 19)
        XCTAssertNotNil(store.bePortfolioError)
        XCTAssertTrue(store.beOverviewFailed)
        XCTAssertFalse(store.canFundTradingAccount)
    }

    func testHomeShowsSavedValuesWhilePortfolioReadsArePending() async throws {
        let store = try store(); defer { clean(store) }
        let accountID = "cached-account"
        let cached = ["account_id":accountID, "total":19, "bonds":0, "currencies":19,
                      "expected_yield":0, "positions":[]] as [String: Any]
        store.beSelected = accountID
        store.beAccounts = [BAccount(id: accountID, name: "Счёт", balance: 0)]
        store.bePortfolio = try decode(BPortfolio.self, cached)
        store.portfolioSnapshotMode = "sandbox"
        let snapshot = try JSONDecoder().decode(AppSnapshot.self, from: JSONEncoder().encode(store.snapshot()))
        store.bePortfolio = nil
        store.apply(snapshot)
        store.beState = .connecting
        XCTAssertEqual(store.connectedAccountTotal, 19)
        XCTAssertEqual(store.homeAccountPortfolio?.currencies, 19)
        XCTAssertTrue(store.isRefreshingHomeAccount)
        store.beState = .online("contract")

        let portfolioStarted = expectation(description: "Portfolio request")
        let overviewStarted = expectation(description: "Overview request")
        var portfolio: PreferencesURLProtocol?
        var overview: PreferencesURLProtocol?
        PreferencesURLProtocol.handlers.set { request in
            switch request.request.url?.path {
            case "/v1/accounts": request.reply(["selected":accountID, "accounts":[["id":accountID, "name":"Счёт", "balance":0]]])
            case "/v1/accounts/\(accountID)/portfolio": portfolio = request; portfolioStarted.fulfill()
            case "/v1/accounts/\(accountID)/overview": overview = request; overviewStarted.fulfill()
            case "/v1/declaration": request.reply(["declaration":NSNull()])
            case "/v1/order": request.reply(["order":NSNull()])
            case "/v1/portfolio/reminders": request.reply(["reminders":[]])
            default: request.reply(["feed":[]])
            }
        }
        let refresh = Task { try await store.beRefresh() }
        await fulfillment(of: [portfolioStarted, overviewStarted], timeout: 3)
        XCTAssertEqual(store.connectedAccountTotal, 19)
        XCTAssertTrue(store.isRefreshingHomeAccount)
        portfolio?.reply(cached.merging(["total":27, "currencies":27]) { _, fresh in fresh })
        overview?.reply(["account_id":accountID, "total":27, "cash":27])
        try await refresh.value
        XCTAssertEqual(store.connectedAccountTotal, 27)
        XCTAssertFalse(store.isRefreshingHomeAccount)
        XCTAssertEqual(store.snapshot().portfolioMode, "sandbox")
    }

    func testHomeRejectsSavedPortfolioFromADifferentTradingMode() throws {
        let store = try store(); defer { clean(store) }
        store.beSelected = "account"
        store.bePortfolio = try decode(BPortfolio.self, ["account_id":"account", "total":19,
            "bonds":0, "currencies":19, "expected_yield":0, "positions":[]])
        store.portfolioSnapshotMode = "production"
        XCTAssertNil(store.connectedAccountTotal)
        store.beTradingMode = try decode(BTradingMode.self, mode("production"))
        XCTAssertEqual(store.connectedAccountTotal, 19)
        store.beSelected = "another-account"
        XCTAssertNil(store.connectedAccountTotal)
    }

    func testLateAccountResponseFromOldModeCannotRestoreOldBalance() async throws {
        let store = try store(); defer { clean(store) }
        var held: PreferencesURLProtocol?
        let started = expectation(description: "Old account request started")
        PreferencesURLProtocol.handlers.set { request in
            switch request.request.url?.path {
            case "/v1/accounts": held = request; started.fulfill()
            default: XCTFail("Unexpected request")
            }
        }
        let previous = Task { try await store.beRefresh() }
        await fulfillment(of: [started], timeout: 3)
        PreferencesURLProtocol.handlers.set { request in
            switch request.request.url?.path {
            case "/v1/trading-mode": request.reply(self.mode("production"))
            case "/v1/accounts": request.reply(["selected":NSNull(), "accounts":[]])
            case "/v1/declaration": request.reply(["declaration":NSNull()])
            case "/v1/order": request.reply(["order":NSNull()])
            case "/v1/portfolio/reminders": request.reply(["reminders":[]])
            default: XCTFail("Unexpected request: \(request.request.url?.path ?? "")"); request.fail()
            }
        }
        let observation = store.$beTradingMode.dropFirst().sink { mode in
            if mode?.selected == "production" { held?.reply(["selected":"old-sandbox", "accounts":[]]) }
        }
        await store.beChooseTradingMode("production")
        withExtendedLifetime(observation) {}
        do { try await previous.value; XCTFail("Late response must be rejected") }
        catch {
            let value = error as NSError
            XCTAssertTrue(error is CancellationError ||
                          (value.domain == NSURLErrorDomain && value.code == NSURLErrorCancelled),
                          "Expected cancellation, got \(error)")
        }
        XCTAssertNil(store.beSelected)
        XCTAssertNil(store.bePortfolio)
    }
}
