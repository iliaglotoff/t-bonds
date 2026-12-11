import Foundation

struct ScreenReadScope: Hashable {
    let session: UUID
    let trading: UUID
    let account: String?
    let mode: String?
}

struct ScreenReadKey: Hashable {
    let scope: ScreenReadScope
    let resource: String
    let period: String
}

extension AppStore {
    var screenReadScope: ScreenReadScope {
        ScreenReadScope(session: sessionGeneration, trading: tradingGeneration,
                        account: beSelected, mode: beTradingMode?.selected)
    }

    /// Keep authentication, context checks and cancellation on cache hits as well as misses.
    func screenRead<Value>(_ cache: ScreenReadCache<ScreenReadKey, Value>, resource: String = "",
                           period: String = "", force: Bool = false,
                           fetch: @escaping (BackendClient) async throws -> Value) async throws -> Value {
        let key = ScreenReadKey(scope: screenReadScope, resource: resource, period: period)
        let result = try await call { client in
            try await cache.value(for: key, force: force) { try await fetch(client) }
        }
        guard key.scope == screenReadScope else { throw CancellationError() }
        return result
    }

    func invalidatePortfolioReads() {
        invalidateConstructorRange()
        overviewGeneration = UUID()
        overviewCache.invalidate()
        bondCardCache.invalidate()
        // После сделки старые налоги не показываем даже на мгновение.
        taxesCache.invalidate()
        lastTaxes = nil
    }

    /// Последний полный ответ для этого счёта, если он есть.
    var rememberedTaxes: BTaxSummary? { lastTaxes.flatMap { $0.scope == screenReadScope ? $0.value : nil } }

    /// Налоги выбранного счёта. Одновременные запросы (заранее из портфеля и с самой вкладки) не дублируются.
    func loadTaxes(force: Bool = false) async throws -> BTaxSummary {
        guard let account = beSelected else { throw CancellationError() }
        let key = ScreenReadKey(scope: screenReadScope, resource: account, period: "")
        let result = try await call(contextBound: false) { client in
            try await taxesCache.value(for: key, force: force) { try await client.taxes(account) }
        }
        guard key.scope == screenReadScope else { throw CancellationError() }
        if result.isComplete { lastTaxes = (key.scope, result) }
        return result
    }

    func clearMarketReads() {
        bondChartCache.invalidate()
        catalogCache.invalidate()
        catalogScope = nil
        catalog = nil
        catalogFailed = false
    }

    func loadCatalog(force: Bool = false) async {
        let scope = screenReadScope
        if catalogScope != scope {
            catalogScope = scope
            catalog = nil
        }
        if catalogFailed { catalogFailed = false }
        do {
            let result = try await screenRead(catalogCache, force: force) { try await $0.bondCatalog() }
            if catalog != result { catalog = result }
        } catch {
            guard !Task.isCancelled, scope == screenReadScope, catalog == nil else { return }
            catalogFailed = true
        }
    }
}
