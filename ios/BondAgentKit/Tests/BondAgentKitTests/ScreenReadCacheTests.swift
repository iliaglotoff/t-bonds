import Foundation
import Testing
@testable import BondAgentKit

@MainActor
struct ScreenReadCacheTests {
    @Test func testFreshHitsExpiryForceAndBoundedCapacity() async throws {
        var clock = 0.0
        let cache = ScreenReadCache<String, Int>(lifetime: 20, capacity: 2, now: { clock })
        var calls = 0
        func read(_ key: String, force: Bool = false) async throws -> Int {
            try await cache.value(for: key, force: force) { calls += 1; return calls }
        }
        let initial = try await read("month")
        let repeatVisit = try await read("month")
        #expect(initial == repeatVisit)
        #expect(calls == 1)
        clock = 20
        let expired = try await read("month")
        let refreshed = try await read("month", force: true)
        #expect(expired == 2)
        #expect(refreshed == 3)
        clock += 1
        _ = try await read("week")
        _ = try await read("year")
        _ = try await read("month")
        #expect(calls == 6)
    }

    @Test func testFailedOrEmptyResponseIsRetried() async throws {
        let cache = ScreenReadCache<String, Int>(lifetime: 60, capacity: 2, cacheable: { $0 > 0 })
        do {
            _ = try await cache.value(for: "bond") { throw URLError(.timedOut) }
            Issue.record("Expected a timeout")
        } catch let error as URLError { #expect(error.code == .timedOut) }
        let empty = try await cache.value(for: "bond") { 0 }
        let recovered = try await cache.value(for: "bond") { 21 }
        #expect(empty == 0)
        #expect(recovered == 21)
    }

    @Test func testInvalidatedSlowReadCannotOverwriteItsReplacement() async throws {
        let cache = ScreenReadCache<String, Int>(lifetime: 20, capacity: 2)
        var completion: CheckedContinuation<Int, Never>?
        let old = Task { try await cache.value(for: "account") { await withCheckedContinuation { completion = $0 } } }
        while completion == nil { await Task.yield() }
        cache.invalidate()
        let fresh = try await cache.value(for: "account") { 100 }
        completion?.resume(returning: 1)
        do { _ = try await old.value; Issue.record("Expected invalidation") } catch is CancellationError {}
        let stillFresh = try await cache.value(for: "account") { Issue.record("Duplicate read"); return 2 }
        #expect(fresh == 100)
        #expect(stillFresh == 100)
    }

    @Test func testClosingViewDoesNotCancelSharedRequest() async throws {
        let cache = ScreenReadCache<String, Int>(lifetime: 20, capacity: 2)
        var completion: CheckedContinuation<Int, Never>?
        let firstView = Task { try await cache.value(for: "month") { await withCheckedContinuation { completion = $0 } } }
        while completion == nil { await Task.yield() }
        firstView.cancel()
        let nextView = Task { try await cache.value(for: "month") { Issue.record("Duplicate load"); return 0 } }
        await Task.yield()
        completion?.resume(returning: 4)
        do { _ = try await firstView.value; Issue.record("Closed view got a result") } catch is CancellationError {}
        let result = try await nextView.value
        #expect(result == 4)
    }
}
