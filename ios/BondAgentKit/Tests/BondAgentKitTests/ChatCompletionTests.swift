import XCTest
import Combine
@testable import BondAgentKit

private final class ChatURLProtocol: URLProtocol, @unchecked Sendable {
    final class Handlers: @unchecked Sendable {
        private let lock = NSLock()
        private var value: ((ChatURLProtocol) -> Void)?
        func set(_ handler: ((ChatURLProtocol) -> Void)?) { lock.lock(); value = handler; lock.unlock() }
        func run(_ request: ChatURLProtocol) {
            lock.lock(); let handler = value; lock.unlock()
            handler?(request)
        }
    }
    static let handlers = Handlers()
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() { Self.handlers.run(self) }
    override func stopLoading() {}

    func done(_ reply: [String: Any], close: Bool = true) {
        let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: "HTTP/1.1",
                                       headerFields: ["Content-Type":"text/event-stream"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        let data = try! JSONSerialization.data(withJSONObject: ["type":"done", "result":reply])
        client?.urlProtocol(self, didLoad: Data("data: ".utf8) + data + Data("\n\n".utf8))
        if close { client?.urlProtocolDidFinishLoading(self) }
    }
}

final class ChatCompletionTests: XCTestCase, @unchecked Sendable {
    @MainActor
    private func store() -> AppStore {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [ChatURLProtocol.self]
        let store = AppStore()
        store.restoringState = true // isolated test account, no persistence/sync side effects
        store.backendSession = URLSession(configuration: configuration)
        store.be.baseURL = "https://chat-completion.example"
        store.be.token = "synthetic-test-token"
        store.accountUser = BUser(id: "chat-completion", username: "contract")
        return store
    }

    private func submittedReply() throws -> [String: Any] {
        let url = try XCTUnwrap(Bundle.module.url(forResource: "v1", withExtension: "json", subdirectory: "Fixtures"))
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
        let cases = try XCTUnwrap(json["cases"] as? [[String: Any]])
        var reply = try XCTUnwrap(cases.first { $0["id"] as? String == "POST /v1/chat" }?["response"] as? [String: Any])
        var order = try XCTUnwrap(reply["order"] as? [String: Any])
        order["status"] = "submitted"
        reply["order"] = order
        reply["basket"] = NSNull(); reply["table"] = NSNull()
        return reply
    }

    @MainActor
    private func checkCompletion(previouslySubmitted: Bool) async throws {
        let store = store()
        defer {
            store.sessionGeneration = UUID()
            store.cancelAccountRefreshes()
            store.backendSession.invalidateAndCancel()
            ChatURLProtocol.handlers.set(nil)
        }
        let reply = try submittedReply()
        var previous = try XCTUnwrap(reply["order"] as? [String: Any])
        previous["status"] = previouslySubmitted ? "submitted" : "pending"
        store.beOrder = try JSONDecoder().decode(BOrder.self, from: JSONSerialization.data(withJSONObject: previous))
        let completed = expectation(description: "Both answers complete and queued message is sent")
        completed.expectedFulfillmentCount = 2
        let refresh = previouslySubmitted ? nil : expectation(description: "Account refresh started independently")
        var observations = Set<AnyCancellable>()
        store.$beBusy.dropFirst().filter { !$0 }.sink { _ in completed.fulfill() }.store(in: &observations)
        ChatURLProtocol.handlers.set { request in
            switch request.request.url?.path {
            case "/v1/chat/stream":
                // The final event must finish chat even when the HTTP connection stays open.
                request.done(reply, close: previouslySubmitted)
            case "/v1/accounts":
                if previouslySubmitted { XCTFail("An old submitted order caused an unnecessary account refresh") }
                refresh?.fulfill()
                // Deliberately never return: slow portfolio sync must not block the chat queue.
            default: XCTFail("Unexpected request: \(request.request.url?.path ?? "")")
            }
        }
        store.beChat("Что в портфеле?")
        store.beChat("Следующий вопрос")
        XCTAssertEqual(store.beQueue, ["Следующий вопрос"])
        if previouslySubmitted { await fulfillment(of: [completed], timeout: 5) }
        else { await fulfillment(of: [completed, try XCTUnwrap(refresh)], timeout: 5) }
        XCTAssertFalse(store.beBusy)
        XCTAssertTrue(store.beQueue.isEmpty)
        XCTAssertNil(store.beStreamStartedAt)
        XCTAssertTrue(store.beStreamText.isEmpty)
        XCTAssertEqual(store.chat.filter { $0.me }.map(\.text), ["Что в портфеле?", "Следующий вопрос"])
        XCTAssertEqual(store.chat.filter { !$0.me }.count, 2)
        withExtendedLifetime(observations) {}
    }

    @MainActor
    func testOldSubmittedOrderDoesNotRefreshPortfolioOrBlockQueuedMessage() async throws {
        try await checkCompletion(previouslySubmitted: true)
    }

    @MainActor
    func testNewSubmissionRefreshesInBackgroundWithoutWaitingForHTTPClosure() async throws {
        try await checkCompletion(previouslySubmitted: false)
    }

    @MainActor
    func testReadOnlyReportKeepsPreviousOrderOffReport() async throws {
        let store = store()
        defer {
            store.sessionGeneration = UUID()
            store.backendSession.invalidateAndCancel()
            ChatURLProtocol.handlers.set(nil)
        }
        var report = try submittedReply()
        var order = try XCTUnwrap(report["order"] as? [String: Any])
        order["status"] = "pending"
        let pending = try JSONDecoder().decode(BOrder.self, from: JSONSerialization.data(withJSONObject: order))
        store.beOrder = pending
        report["order"] = NSNull()
        report["rebalance"] = NSNull()
        report["reply"] = "Проверка ребалансировки"
        let done = expectation(description: "Report received")
        let observation = store.$beBusy.dropFirst().filter { !$0 }.sink { _ in done.fulfill() }
        ChatURLProtocol.handlers.set { request in
            XCTAssertEqual(request.request.url?.path, "/v1/chat/stream")
            request.done(report)
        }
        store.beChat("/rebalance_check")
        await fulfillment(of: [done], timeout: 5)
        XCTAssertEqual(store.beOrder, pending)
        XCTAssertEqual(store.chat.last?.text, "Проверка ребалансировки")
        XCTAssertNil(store.chat.last?.order)
        withExtendedLifetime(observation) {}
    }

    @MainActor
    func testPreloadedSaleAttachesToAnswerOnceEvenWhenRepeatedInLaterReply() async throws {
        let store = store()
        defer {
            store.sessionGeneration = UUID()
            store.cancelAccountRefreshes()
            store.backendSession.invalidateAndCancel()
            ChatURLProtocol.handlers.set(nil)
        }
        var reply = try submittedReply()
        var order = try XCTUnwrap(reply["order"] as? [String: Any])
        order["status"] = "pending"
        order["direction"] = "ORDER_DIRECTION_SELL"
        order["order_type"] = "ORDER_TYPE_LIMIT"
        order["price"] = "88.97"
        order["price_type"] = "PRICE_TYPE_POINT"
        reply["order"] = order
        reply["rebalance"] = NSNull()
        reply["reply"] = "Подготовлена продажа. Подтвердите карточку."
        // /v1/order finished before the chat's final SSE frame.
        store.beOrder = try JSONDecoder().decode(BOrder.self, from: JSONSerialization.data(withJSONObject: order))
        let completed = expectation(description: "Sale and follow-up complete")
        completed.expectedFulfillmentCount = 2
        var observations = Set<AnyCancellable>()
        store.$beBusy.dropFirst().filter { !$0 }.sink { _ in completed.fulfill() }.store(in: &observations)
        ChatURLProtocol.handlers.set { request in
            XCTAssertEqual(request.request.url?.path, "/v1/chat/stream")
            request.done(reply)
        }
        store.beChat("Продай 1 штуку ОФЗ 26241")
        store.beChat("Покажи заявку")
        await fulfillment(of: [completed], timeout: 5)
        let answers = store.chat.filter { !$0.me }
        XCTAssertEqual(answers.count, 2)
        XCTAssertEqual(answers.first?.order, store.beOrder?.request_id)
        XCTAssertNil(answers.last?.order)
        XCTAssertTrue(try XCTUnwrap(store.beOrder).isSell)
        XCTAssertEqual(store.beOrder?.priceText, "88,97% номинала")
        withExtendedLifetime(observations) {}
    }
}
