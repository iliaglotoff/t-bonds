import XCTest
@testable import BondAgentKit

final class SessionTests: XCTestCase {
    func testPINVerifierSurvivesRestartAndRejectsWrongDigits() throws {
        var pin = try PINRecord(pin: "2479")
        XCTAssertFalse(try pin.verify("1111"))
        let encoded = try JSONEncoder().encode(pin)
        XCTAssertFalse(String(decoding: encoded, as: UTF8.self).contains("2479"))
        var restored = try JSONDecoder().decode(PINRecord.self, from: encoded)
        XCTAssertEqual(restored.failures, 1)
        XCTAssertTrue(try restored.verify("2479"))
        XCTAssertEqual(restored.failures, 0)
        XCTAssertNil(restored.retryAt)
        XCTAssertNotEqual(try PINRecord(pin: "2479").digest, pin.digest)
    }

    func testPINBackoffPersistsAndCannotBeBypassedWithCorrectPIN() throws {
        var pin = try PINRecord(pin: "2479")
        let now = Date(timeIntervalSince1970: 1000)
        for _ in 0..<5 { XCTAssertFalse(try pin.verify("1111", now: now)) }
        var restarted = try JSONDecoder().decode(PINRecord.self, from: JSONEncoder().encode(pin))
        XCTAssertEqual(restarted.retryAt, now.addingTimeInterval(30))
        XCTAssertFalse(try restarted.verify("2479", now: now.addingTimeInterval(10)))
        XCTAssertTrue(try restarted.verify("2479", now: now.addingTimeInterval(31)))
        XCTAssertThrowsError(try PINRecord(pin: "１２３４"))
        XCTAssertThrowsError(try PINRecord(pin: "123"))
    }

    @MainActor
    func testBackgroundPreservesUnlockedSessionAndMessages() {
        let store = AppStore()
        store.accountUser = BUser(id: "lock-test", username: "alice")
        store.chat = [ChatMsg(me: true, text: "Сохранённый вопрос")]
        store.pinLocked = false
        store.didEnterBackground()
        XCTAssertFalse(store.pinLocked)
        XCTAssertNotNil(store.accountUser)
        XCTAssertEqual(store.chat.first?.text, "Сохранённый вопрос")
    }

    func testOlderProposalStillDecodesWithoutEventDate() throws {
        let original = Proposal(id: "old-proposal", kind: .down, ts: "11:30")
        var json = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(original)) as? [String: Any])
        json.removeValue(forKey: "at")
        let restored = try JSONDecoder().decode(Proposal.self, from: JSONSerialization.data(withJSONObject: json))
        XCTAssertEqual(restored.id, original.id)
        XCTAssertEqual(restored.ts, original.ts)
    }

    func testConfigNeverEncodesCredentials() throws {
        var config = BackendConfig()
        config.token = "private-token"
        config.password = "private-password"
        let data = try JSONEncoder().encode(config)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertNil(json["token"])
        XCTAssertNil(json["password"])
        let legacy = Data("{\"baseURL\":\"https://example.org\",\"token\":\"legacy-token\",\"password\":\"legacy-password\"}".utf8)
        let loaded = try JSONDecoder().decode(BackendConfig.self, from: legacy)
        XCTAssertEqual(loaded.token, "legacy-token")
        XCTAssertTrue(loaded.password.isEmpty)
    }

    func testSessionIsStoredInKeychainByServer() throws {
        let server = "https://session-test-\(UUID().uuidString).example"
        defer { SessionVault.remove(server: server) }
        let session = SavedSession(user: BUser(id: "user-1", username: "alice"), token: "private-token")
        do { try SessionVault.save(session, server: server) }
        catch let error as NSError where error.domain == NSOSStatusErrorDomain && error.code == -34018 {
            throw XCTSkip("Swift Package logic runner has no Keychain entitlement; verify persistence in the signed app host.")
        }
        XCTAssertEqual(SessionVault.load(server: server)?.user, session.user)
        XCTAssertEqual(SessionVault.load(server: server)?.token, session.token)
        XCTAssertNil(SessionVault.load(server: server + "/other"))
        SessionVault.remove(server: server)
        XCTAssertNil(SessionVault.load(server: server))
    }

    @MainActor
    func testSnapshotRestoresHoldingsRulesChatAndContext() throws {
        let store = AppStore()
        store.accountUser = BUser(id: "test-user", username: "alice")
        store.acc = Account(hold: [Holding(id: "ofz35", qty: 7, buy: 100)], cash: 250, dep: 10000)
        store.decl = Decl()
        store.declV = 3
        store.paused = true
        store.chat = [ChatMsg(me: true, text: "Запомни мой вопрос"), ChatMsg(me: false, text: "Помню")]
        store.beContext = [BContextMsg(role: "user", content: "Запомни мой вопрос")]
        store.beSelected = "selected-sandbox"
        store.seenReminderIDs = ["already-seen"]
        store.goals = [InvestGoal(kind: .flat, title: "На квартиру", target: 3_000_000,
                                 deadline: Date(timeIntervalSince1970: 1_950_000_000), monthly: 25_000, sharePct: 50)]
        let encoded = try JSONEncoder().encode(store.snapshot())
        let fresh = AppStore()
        fresh.apply(try JSONDecoder().decode(AppSnapshot.self, from: encoded))
        XCTAssertEqual(fresh.acc?.hold.first?.qty, 7)
        XCTAssertEqual(fresh.acc?.cash, 250)
        XCTAssertEqual(fresh.declV, 3)
        XCTAssertTrue(fresh.paused)
        XCTAssertEqual(fresh.chat.map(\.text), store.chat.map(\.text))
        XCTAssertEqual(fresh.chat.first?.id, store.chat.first?.id)
        XCTAssertEqual(fresh.beContext, store.beContext)
        XCTAssertEqual(fresh.seenReminderIDs, store.seenReminderIDs)
        XCTAssertEqual(fresh.beSelected, "selected-sandbox")
        XCTAssertEqual(fresh.goals, store.goals)
        var legacy = try XCTUnwrap(JSONSerialization.jsonObject(with: encoded) as? [String: Any])
        legacy.removeValue(forKey: "goals")
        fresh.apply(try JSONDecoder().decode(AppSnapshot.self, from: JSONSerialization.data(withJSONObject: legacy)))
        XCTAssertTrue(fresh.goals.isEmpty)
        XCTAssertEqual(fresh.chat.map(\.text), store.chat.map(\.text))
        let other = BUser(id: "different-user", username: "bob")
        XCTAssertNotEqual(try store.snapshotURL(other), try store.snapshotURL(store.accountUser!))
    }

    @MainActor
    func testInvalidatingSessionClearsPreviousAccountState() {
        let store = AppStore()
        store.accountUser = BUser(id: "test-user", username: "alice")
        store.chat = [ChatMsg(me: false, text: "Личные данные")]
        store.beContext = [BContextMsg(role: "assistant", content: "Личные данные")]
        store.decl = Decl()
        store.seenReminderIDs = ["private-reminder"]
        store.goals = [InvestGoal(kind: .trip, title: "Отпуск", target: 300_000,
                                 deadline: Date(), monthly: 20_000, sharePct: 50)]
        store.be.baseURL = "https://logout-test-\(UUID().uuidString).example"
        let generation = store.sessionGeneration
        store.invalidateSession()
        XCTAssertNil(store.accountUser)
        XCTAssertNil(store.decl)
        XCTAssertTrue(store.chat.isEmpty)
        XCTAssertTrue(store.beContext.isEmpty)
        XCTAssertTrue(store.seenReminderIDs.isEmpty)
        XCTAssertTrue(store.goals.isEmpty)
        XCTAssertNotEqual(generation, store.sessionGeneration)
    }

    @MainActor
    func testReplacedOrderCannotBeConfirmedFromAnOpenReview() {
        let store = AppStore()
        let order = BOrder(request_id: "replacement", account_id: "sandbox", instrument_id: "BOND_TQCB",
                           instrument_name: "Другая облигация", quantity: 1, price: "99",
                           order_type: "ORDER_TYPE_LIMIT", rationale: "", status: "pending", confirmation_code: "new")
        store.beSelected = order.account_id
        store.beOrder = order
        store.beEstimateFor = order.request_id
        store.beEstimate = .o([:])

        store.beConfirmOrder("previous-order")

        XCTAssertFalse(store.beOrderBusy)
        XCTAssertEqual(store.beOrder, order)
        XCTAssertEqual(store.beEstimateFor, order.request_id)
    }

    func testJSONCellsKeepTheirAPIEncoding() throws {
        let data = try JSONEncoder().encode([JSONCell.s("value"), .n(12.5), .b(true), .null])
        let restored = try JSONDecoder().decode([JSONCell].self, from: data)
        XCTAssertEqual(restored, [.s("value"), .n(12.5), .b(true), .null])
    }

    func testRestoredToolStepsStayVisibleWithoutDuplicateRunningEvents() {
        let running = BEvent(id: "step-1", label: "Каталог T-Invest", status: "running", detail: nil)
        let done = BEvent(id: "step-1", label: "Каталог T-Invest", status: "done", detail: "Получены данные")
        let saved = SavedChatMessage(id: UUID().uuidString, me: false, text: "Готово", created_at: 0, events: [running, done])
        let restored = saved.message
        XCTAssertEqual(restored.events, ["✓ Каталог T-Invest"])
        XCTAssertEqual(restored.evts.count, 1)
        XCTAssertEqual(restored.evts.first?.status, "done")
    }

    @MainActor
    func testPreviousAccountsResponseCannotRestoreItsSession() async throws {
        let store = AppStore()
        store.be.baseURL = "https://stale-response-\(UUID().uuidString).example"
        store.be.token = "old-token"
        store.accountUser = BUser(id: "old", username: "old-user")
        let request = Task {
            try await store.call { _ in
                try await Task.sleep(nanoseconds: 60_000_000)
                return "previous account data"
            }
        }
        try await Task.sleep(nanoseconds: 10_000_000)
        store.invalidateSession()
        let next = BUser(id: "new", username: "new-user")
        store.accountUser = next
        do {
            _ = try await request.value
            XCTFail("A previous account's response was accepted")
        } catch is CancellationError {}
        XCTAssertEqual(store.accountUser, next)
    }
}
