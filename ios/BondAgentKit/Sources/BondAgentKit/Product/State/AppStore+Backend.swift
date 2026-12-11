import ImageIO
import UniformTypeIdentifiers
import Foundation
import UIKit

// Связь приложения с бэкендом: вход, счета песочницы, декларация, чат агента, заявки.
enum ChatUploadSource {
    case file(URL)
    case photo(@Sendable () async throws -> Data)

    var filename: String {
        switch self {
        case .file(let url): return url.lastPathComponent
        case .photo: return "Фото-\(UUID().uuidString.prefix(6)).jpg"
        }
    }

    func contents() async throws -> (Data, String?) {
        switch self {
        case .file(let url):
            return try await Task.detached(priority: .utility) {
                let scoped = url.startAccessingSecurityScopedResource()
                defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                let handle = try FileHandle(forReadingFrom: url)
                defer { try? handle.close() }
                let maxSize = 20 * 1024 * 1024
                let data = try handle.read(upToCount: maxSize + 1) ?? Data()
                guard !data.isEmpty, data.count <= maxSize else {
                    throw BackendError.http(422, data.isEmpty ? "Файл пуст" : "Файл больше 20 МБ")
                }
                return (data, UTType(filenameExtension: url.pathExtension)?.preferredMIMEType)
            }.value
        case .photo(let load):
            let original = try await load()
            return try await Task.detached(priority: .utility) {
                let options: [CFString: Any] = [
                    kCGImageSourceCreateThumbnailFromImageAlways: true,
                    kCGImageSourceCreateThumbnailWithTransform: true,
                    kCGImageSourceThumbnailMaxPixelSize: 2200,
                ]
                let result = NSMutableData()
                guard let image = CGImageSourceCreateWithData(original as CFData, nil),
                      let thumbnail = CGImageSourceCreateThumbnailAtIndex(image, 0, options as CFDictionary),
                      let writer = CGImageDestinationCreateWithData(result, UTType.jpeg.identifier as CFString, 1, nil)
                else { throw BackendError.http(422, "Не удалось открыть выбранное фото") }
                CGImageDestinationAddImage(writer, thumbnail, [kCGImageDestinationLossyCompressionQuality: 0.9] as CFDictionary)
                guard CGImageDestinationFinalize(writer) else {
                    throw BackendError.http(422, "Не удалось обработать фото")
                }
                return (result as Data, UTType.jpeg.preferredMIMEType)
            }.value
        }
    }
}

extension AppStore {
    /// Отмена устаревшего запроса — штатная часть жизненного цикла приложения,
    /// а не отказ сервера или T-Invest. URLSession сообщает её как URLError,
    /// Swift concurrency — как CancellationError.
    private static func isRequestCancellation(_ error: Error) -> Bool {
        if error is CancellationError { return true }
        let value = error as NSError
        return value.domain == NSURLErrorDomain && value.code == NSURLErrorCancelled
    }

    private var client: BackendClient {
        var config = be
        if let server = authenticatedServer { config.baseURL = server }
        return BackendClient(config: config, session: backendSession)
    }

    /// Вызов с токеном; при 401 один раз перелогинивается.
    func call<T>(contextBound: Bool = true, _ op: (BackendClient) async throws -> T) async throws -> T {
        let owner = sessionGeneration, context = tradingGeneration
        guard !be.token.isEmpty, accountUser != nil else { throw BackendError.unauthorized }
        if contextBound && tradingModeUncertain {
            throw BackendError.http(409, "Обновите торговый режим в профиле перед продолжением")
        }
        do {
            let result = try await op(client)
            guard !Task.isCancelled, owner == sessionGeneration, !contextBound || context == tradingGeneration else { throw CancellationError() }
            if case .offline = beState {
                // Сервер снова ответил (например, после разового сбоя сети во время выкатки). Без этого приложение
                // оставалось «без связи»: чат работал, а переключатели профиля и пополнение были заблокированы.
                beState = .connecting
                Task { [weak self] in await self?.beConnect() }
            }
            return result
        } catch BackendError.unauthorized {
            if owner == sessionGeneration { invalidateSession() }
            throw BackendError.unauthorized
        }
    }

    public var beOnline: Bool { if case .online = beState { return true }; return false }
    /// A disconnected authenticated account must never fall back to demo money.
    public var usesServerAccount: Bool { accountUser != nil || be.enabled }
    public var canFundTradingAccount: Bool {
        beOnline && !tradingModeUncertain && beTradingMode?.selected == "sandbox" && beMaxPayIn > 0 && beSelected != nil
    }
    /// Есть ли у клиента бумаги: с сервером смотрим его счёт в T-Invest, без него — демо-счёт.
    public var hasPortfolio: Bool {
        guard usesServerAccount else { return acc != nil }
        if let o = beOverview { return !o.positions.isEmpty }
        return bePortfolio?.positions.contains { $0.instrument_type != "currency" } ?? false
    }
    /// Свободные рубли на счёте клиента.
    /// Сколько можно вложить сейчас: без рублей, заблокированных под активные заявки.
    var beFreeCash: Double { beOverview.map { $0.free_cash ?? $0.cash } ?? bePortfolio?.currencies ?? 0 }

    /// Диапазон бегунка доходности на выбранный срок и сумму покупки. Новый запрос отменяет прежний:
    /// срок и сумму двигают часто. Сумма меньше минимальной не передаётся — сервер считает на сумму профиля.
    func loadConstructorRange(amount: Int? = nil, termMonths: Int? = nil) {
        guard beOnline, let d = decl, d.confirmed != false, d.horizon_months >= PortfolioConstructor.minTerm else { return }
        let months = termMonths ?? PortfolioConstructor.term(obChoice, horizon: d.horizon_months)
        let sum = amount.flatMap { $0 >= 1000 ? $0 : nil }
        let profile = constructorProfile
        let key = PortfolioConstructor.RangeKey(profile: profile, months: months, amount: sum)
        // Свежий ответ на тот же запрос уже есть, или такой же запрос уже идёт: ничего не делаем.
        if key == obRangeKey, obRange != nil, PortfolioConstructor.isFresh(obRangeAt) {
            obRangeTask?.cancel()
            obRangeTask = nil; obRangePending = nil; obRangeLoading = false
            return
        }
        if key == obRangePending, obRangeTask != nil { return }
        obRangeTask?.cancel()
        obRangePending = key
        obRangeLoading = true
        obRangeTask = Task {
            do {
                let range = try await call { try await $0.portfolioConstructor(termMonths: months, amount: sum) }
                guard !Task.isCancelled else { return }
                obRange = range; obRangeKey = key; obRangeAt = Date()
            } catch {
                guard !Task.isCancelled else { return }
                obRange = nil; obRangeKey = nil; obRangeAt = nil
            }
            obRangeLoading = false; obRangePending = nil; obRangeTask = nil
        }
    }

    func invalidateConstructorRange() {
        if obRange != nil || obRangeTask != nil { obRangeRevision &+= 1 }
        obRangeTask?.cancel(); obRangeTask = nil; obRange = nil
        obRangeKey = nil; obRangeAt = nil; obRangePending = nil; obRangeLoading = false
    }

    /// Профиль без сохранённой суммы: по нему видно, что диапазон считан для тех же правил.
    var constructorProfile: Decl? { var d = decl; d?.amount_rub = 0; return d }

    /// Диапазон для нынешнего профиля; посчитанный до правки профиля не годится.
    func constructorRange(amount: Int) -> BConstructorRange? {
        guard let d = decl else { return nil }
        let key = PortfolioConstructor.RangeKey(profile: constructorProfile,
                                                months: PortfolioConstructor.term(obChoice, horizon: d.horizon_months),
                                                amount: amount >= 1000 ? amount : nil)
        return obRangeKey == key ? obRange : nil
    }

    /// Диапазон на весь срок и все свободные деньги запрашиваем заранее, как только известен счёт:
    /// для профилей с низким порогом рейтинга сервер считает его до полуминуты, и экран сборки
    /// открывается уже с готовым числом.
    func prefetchConstructorRange() {
        // Экран сборки открывается со сроком профиля и всеми свободными деньгами: этот диапазон и держим свежим.
        // Пока ответ свежий, повторный вызов ничего не запрашивает.
        guard beOnline, let d = decl, d.confirmed != false, !onboarding, beFreeCash >= 1000 else { return }
        loadConstructorRange(amount: Int(beFreeCash.rounded(.down)), termMonths: d.horizon_months)
    }

    /// Шаг «собрал»: сервер собирает портфель по правилам клиента из каталога T-Invest.
    func beBuildSetupPortfolio(waitForRules: Bool) {
        guard !busy, let d = decl, let dict = declDict(d) as? [String: Any] else { return }
        busy = true; obBuildNote = nil
        Task {
            defer { busy = false }
            do {
                if waitForRules {  // правила только что изменили — сначала они должны дойти до сервера
                    try await saveDeclaration(dict)
                }
                let months = PortfolioConstructor.term(obChoice, horizon: d.horizon_months)
                let pick = PortfolioConstructor.request(obChoice, horizon: d.horizon_months,
                                                        range: PortfolioConstructor.range(constructorRange(amount: d.amount_rub), termMonths: months))
                let r = try await call { try await $0.buildPortfolio(amount: d.amount_rub, termMonths: pick.termMonths, targetYield: pick.targetYield) }
                guard let b = r.basket else { obBuildNote = r.reply; return }
                beBaskets[b.request_id] = b
                obBasketID = b.request_id
                obMarketClosed = r.market_closed == true
                logAudit("backend_build_portfolio", ["request_id": b.request_id, "legs": b.legs?.count ?? 0, "total_rub": b.total_rub ?? 0])
                if obPath.last != .proposal { obPath.append(.proposal) }
            } catch {
                obBuildNote = "Не удалось собрать портфель: \(error.localizedDescription)"
            }
        }
    }

    /// Покупка после настройки закончилась: закрываем настройку и открываем счёт.
    func obFinishOnline(open screen: AgentScreen? = nil) {
        onboarding = false; obPath = []; obBasketID = nil
        // После покупки клиент смотрит на свой портфель, а не на ленту агента, что бы ни было открыто раньше.
        portfolioTab = "Детали"
        openAccount()
        if let screen { open(screen) }
        Task { try? await beRefresh(force: true) }
    }

    /// Правила с сервера → локальные правила (тот же вид, что в настройке).
    nonisolated static func declFromServer(_ v: JSONValue) -> Decl? {
        let o = v["declaration"] ?? v
        guard case .o(let m) = o, !m.isEmpty else { return nil }
        func n(_ k: String) -> Double? { if case .n(let x)? = m[k] { return x }; return nil }
        func str(_ k: String) -> String? { if case .s(let x)? = m[k] { return x }; return nil }
        var d = Decl()
        if let x = n("horizon_months") { d.horizon_months = Int(x) }
        if let x = n("amount_rub") { d.amount_rub = Int(x) }
        if let x = n("max_drawdown_pct") { d.max_drawdown_pct = x }
        if let x = str("min_rating") { d.min_rating = x }
        if case .a(let xs)? = m["excluded_sectors"] { d.excluded_sectors = xs.compactMap { if case .s(let t) = $0 { return t }; return nil } }
        if let x = n("max_issuer_share_pct") { d.max_issuer_share_pct = x }
        if let x = n("min_issues") { d.min_issues = Int(x) }
        if let x = n("liquidity_limit_pct_of_daily_turnover") { d.liquidity_limit_pct_of_daily_turnover = x }
        if let x = str("coupon_policy") { d.coupon_policy = x == "cash" ? "payout" : x }
        if let x = n("switch_threshold_rub") { d.switch_threshold_rub = Int(x) }
        if case .b(let x)? = m["qualified_investor"] { d.qualified_investor = x }
        d.profile_type = str("profile_type")
        if case .b(let x)? = m["confirmed"] { d.confirmed = x }
        d.risk_level = n("risk_level").map { Int($0) }
        d.min_gov_share_pct = n("min_gov_share_pct")
        d.max_gov_share_pct = n("max_gov_share_pct")
        d.buy_price_mode = str("buy_price_mode")
        if case .o(let ans)? = m["answers"], !ans.isEmpty {
            d.answers = ans.compactMapValues { v in
                if case .a(let xs) = v { return xs.compactMap { if case .s(let t) = $0 { return t }; return nil } }
                if case .s(let t) = v { return [t] }
                return nil
            }
        }
        if case .a(let xs)? = m["instructions"] {
            d.instructions = xs.compactMap { x in
                guard case .s(let id)? = x["id"], case .s(let text)? = x["text"] else { return nil }
                var item = DeclInstruction(id: id, text: text)
                if case .s(let c)? = x["created_at"] { item.created_at = c }
                if case .s(let k)? = x["kind"] { item.kind = k }
                if case .s(let e)? = x["effect"], !e.isEmpty { item.effect = e }
                return item
            }
        }
        return d
    }

    /// У клиента уже есть счёт T-Bonds: рекламу «открыть» ему не показываем.
    public var hasTradingAccount: Bool { beOnline && beSelected != nil }
    /// Стоимость счёта клиента на сервере — входит в общую сумму на главной.
    public var tradingAccountTotal: Double {
        connectedAccountTotal ?? 0
    }
    /// The home header and account card switch to the same source together.
    public var isLoadingHomeAccount: Bool {
        guard usesServerAccount, beAccountsError == nil else { return false }
        switch beState {
        case .unknown, .connecting: return true
        case .offline, .disabled: return false
        case .online: break
        }
        guard beLoaded else { return true }
        guard !beAccounts.isEmpty, beSelected != nil else { return false }
        if homeAccountOverview != nil { return false }
        if beOverviewFailed || beOverviewUnsupported {
            return homeAccountPortfolio == nil && bePortfolioError == nil
        }
        return true
    }

    var homeAccountOverview: BOverview? {
        guard !tradingModeUncertain, !beOverviewUnsupported, let id = beSelected, let overview = beOverview,
              overview.account_id.isEmpty || overview.account_id == id else { return nil }
        if beOverviewFailed, bePortfolioError == nil, homeAccountPortfolio != nil { return nil }
        return overview
    }

    var homeAccountPortfolio: BPortfolio? {
        guard !tradingModeUncertain, let id = beSelected, let portfolio = bePortfolio, portfolio.account_id == id else { return nil }
        if let cachedMode = portfolioSnapshotMode, let currentMode = beTradingMode?.selected, cachedMode != currentMode {
            return nil
        }
        return portfolio
    }

    public var isRefreshingHomeAccount: Bool {
        usesServerAccount && !tradingModeUncertain && beAccountsError == nil
            && (homeAccountReadPending || isLoadingHomeAccount)
    }

    public var connectedAccountTotal: Double? {
        if let overview = homeAccountOverview { return overview.total }
        if let portfolio = homeAccountPortfolio { return portfolio.total }
        // /accounts keeps accounts selectable even when a balance read fails.
        // Its compatibility fallback of 0 is not evidence of an empty portfolio.
        return nil
    }
    public func homePortfolioTotal(demoBroker: Double) -> Double? {
        usesServerAccount ? connectedAccountTotal : demoBroker + (metrics()?.val ?? 0)
    }
    /// Доход известен только из обзора текущего счёта, а не из общего локального кэша.
    public var connectedAccountGain: Double? {
        homeAccountOverview?.pnl
    }
    public var tradingAccountGain: Double { connectedAccountGain ?? 0 }
    public var beStatusText: String {
        switch beState {
        case .unknown: return "Не подключено"
        case .connecting: return "Подключаемся…"
        case .online(let u): return "В сети как \(u) · счетов: \(beAccounts.count)"
        case .offline(let e): return "Нет связи: \(e)"
        case .disabled: return "Выключено, работает локальный режим"
        }
    }

    public func beConnect() async {
        guard be.enabled else { beState = .disabled; return }
        guard accountUser != nil, !be.token.isEmpty else { beState = .unknown; return }
        let owner = sessionGeneration
        if !beOnline { beState = .connecting }
        do {
            _ = try await call { try await $0.me() }
            guard owner == sessionGeneration else { return }
            beState = .online(be.username)
            async let preferences: Void = beLoadModelPreferences()
            async let suggestion: Void = beLoadInitialSuggestion()
            let modeContext = tradingGeneration
            let mode = try? await call { try await $0.tradingMode() }
            guard owner == sessionGeneration else { return }
            if modeContext == tradingGeneration, let mode {
                if let previous = beTradingMode?.selected ?? portfolioSnapshotMode, previous != mode.selected {
                    clearTradingContext()
                }
                beTradingMode = mode
            }
            do { try await beRefresh() } catch {
                if !Self.isRequestCancellation(error) {
                    beAccountsError = error.localizedDescription
                    logAudit("backend_error", ["op": "accounts", "error": error.localizedDescription])
                }
            }
            _ = await (preferences, suggestion)
        } catch {
            guard owner == sessionGeneration, accountUser != nil else { return }
            guard !Self.isRequestCancellation(error) else { return }
            beState = .offline(error.localizedDescription)
        }
    }

    private func beLoadInitialSuggestion() async {
        guard beSuggestion.isEmpty else { return }
        let owner = sessionGeneration, context = tradingGeneration
        let suggestion = try? await call { try await $0.suggestion() }
        guard owner == sessionGeneration, context == tradingGeneration, beSuggestion.isEmpty else { return }
        beSuggestion = suggestion ?? ""
    }

    public func beSave() {
        if let server = authenticatedServer, server != be.baseURL { invalidateSession(); be.save(); return }
        if let user = accountUser { try? SessionVault.save(SavedSession(user: user, token: be.token), server: be.baseURL) }
        be.save(); Task { await beConnect() }
    }

    public func refreshTradingAccount() async {
        if !beOnline { await beConnect(); return }
        let owner = sessionGeneration, context = tradingGeneration
        do { try await beRefresh() }
        catch is CancellationError { return }
        catch {
            guard !Self.isRequestCancellation(error) else { return }
            guard owner == sessionGeneration, context == tradingGeneration else { return }
            beAccountsError = error.localizedDescription
        }
    }

    func cancelAccountRefreshes() {
        accountRefreshID = UUID()
        accountRefreshTask?.cancel(); accountRefreshTask = nil
        homeAccountReadPending = false
        invalidatePortfolioReads()
        accountNoticesTask?.cancel(); accountNoticesTask = nil; accountNoticesUpdatedAt = nil
    }

    /// Screens joining the same refresh share its GETs. A confirmed mutation starts a fresh read.
    func beRefresh(force: Bool = false) async throws {
        if force { cancelAccountRefreshes() }
        if let task = accountRefreshTask { return try await task.value }
        let version = UUID()
        accountRefreshID = version
        homeAccountReadPending = true
        let task = Task { try await self.performAccountRefresh(version) }
        accountRefreshTask = task
        defer {
            if accountRefreshID == version {
                accountRefreshTask = nil
                homeAccountReadPending = false
            }
        }
        try await task.value
    }

    private func performAccountRefresh(_ version: UUID) async throws {
        let owner = sessionGeneration, context = tradingGeneration
        let acc = try await call { try await $0.accounts() }
        guard owner == sessionGeneration, context == tradingGeneration else { throw CancellationError() }
        beAccountsError = nil
        beLoaded = true
        if beAccounts != acc.accounts { beAccounts = acc.accounts }
        let selected = acc.selected ?? acc.accounts.first?.id
        if beSelected != selected {
            invalidatePortfolioReads()
            bePortfolio = nil; beOverview = nil; bePortfolioError = nil; portfolioSnapshotMode = nil
            beSelected = selected
        }
        if let m = acc.max_pay_in { beMaxPayIn = m }
        async let overview: Void = beRefreshOverview(force: true)
        async let details: Void = beRefreshAccountDetails()
        var portfolio: BPortfolio?
        do {
            if let id = beSelected { portfolio = try await call { try await $0.portfolio(id) } } else { portfolio = nil }
            guard owner == sessionGeneration, context == tradingGeneration else { throw CancellationError() }
            bePortfolioError = nil
        } catch {
            guard owner == sessionGeneration, context == tradingGeneration else { throw CancellationError() }
            portfolio = nil
            if !Self.isRequestCancellation(error) { bePortfolioError = error.localizedDescription }
        }
        guard !Task.isCancelled, accountRefreshID == version, owner == sessionGeneration,
              context == tradingGeneration else { throw CancellationError() }
        if let portfolio, portfolio.account_id == beSelected {
            let mode = beTradingMode?.selected ?? portfolioSnapshotMode
            if bePortfolio != portfolio || portfolioSnapshotMode != mode {
                portfolioSnapshotMode = mode
                bePortfolio = portfolio
            }
        }
        // С сервером у клиента один счёт — настоящий. Демо-счёт и его решения убираем, чтобы не было двух портфелей.
        if self.acc != nil || !props.isEmpty { self.acc = nil; plan = nil; props = []; exec = nil }
        await overview
        if accountRefreshID == version { homeAccountReadPending = false }
        await details
        guard !Task.isCancelled, owner == sessionGeneration, context == tradingGeneration else { throw CancellationError() }
        // Coupon reminders can scan the whole portfolio; they must not hold the account spinner.
        beScheduleAccountNotices()
    }

    /// После отмены на экране «Активные заявки» карточка заявки в чате показывает, что заявка снята.
    func beReloadOrder() async {
        let owner = sessionGeneration, context = tradingGeneration
        guard let order = try? await call({ try await $0.order() }) else { return }
        guard owner == sessionGeneration, context == tradingGeneration else { return }
        if beOrder != order { beOrder = order }
    }

    private func beRefreshAccountDetails() async {
        let owner = sessionGeneration, context = tradingGeneration
        async let pending = try? call { try await $0.order() }
        async let feed: Void = beLoadFeed()
        // Правила, заведённые на другом устройстве или агентом в чате, подтягиваем с сервера.
        // С сервером правила одни — те, что на сервере: по ним собирается портфель и отвечает агент.
        if !onboarding, let v = try? await call({ try await $0.declaration() }), let d = Self.declFromServer(v), d != decl {
            decl = d; draft = d
            if declV == 0 { declV = 1 }
        }
        let order = await pending
        guard !Task.isCancelled, owner == sessionGeneration, context == tradingGeneration else { return }
        if beOrder != order { beOrder = order }
        // Корзину, карточка которой уже в чате, сверяем с сервером (старый сервер без /v1/basket просто пропускаем).
        if !beBaskets.isEmpty, let b = try? await call({ try await $0.basket() }), beBaskets[b.request_id] != nil {
            beBaskets[b.request_id] = b
        }
        await feed
    }

    private func beScheduleAccountNotices() {
        guard beSelected != nil, accountNoticesTask == nil,
              accountNoticesUpdatedAt.map({ Date().timeIntervalSince($0) >= 60 }) ?? true else { return }
        let owner = sessionGeneration, context = tradingGeneration
        accountNoticesTask = Task { [weak self] in
            guard let self, !Task.isCancelled, owner == self.sessionGeneration,
                  context == self.tradingGeneration else { return }
            await self.beCheckReminders()
            guard !Task.isCancelled, owner == self.sessionGeneration, context == self.tradingGeneration else { return }
            self.accountNoticesUpdatedAt = Date(); self.accountNoticesTask = nil
        }
    }

    // MARK: обзор демо-счёта

    /// Обзор активного счёта за период. nil — счёт не выбран.
    /// Ответ 404 запоминаем: на старом сервере карточка показывает прежний список бумаг.
    func beLoadOverview(_ period: String, force: Bool = false) async throws -> BOverview? {
        guard let id = beSelected else { return nil }
        let scope = screenReadScope
        do {
            let overview = try await screenRead(overviewCache, period: period, force: force) {
                try await $0.overview(accountId: id, period: period)
            }
            beOverviewUnsupported = false
            return overview
        } catch BackendError.http(404, let message) {
            guard !Task.isCancelled, scope == screenReadScope else { throw CancellationError() }
            if message.isEmpty || message.contains("Not Found") { beOverviewUnsupported = true }
            throw BackendError.http(404, message)
        }
    }

    /// Месячный обзор для карточки на главной. Ошибки не мешают остальному обновлению.
    func beRefreshOverview(force: Bool = false) async {
        let owner = sessionGeneration, context = tradingGeneration, version = overviewGeneration
        guard let id = beSelected else { beOverview = nil; return }
        do {
            let o = try await beLoadOverview("month", force: force)
            guard !Task.isCancelled, owner == sessionGeneration, context == tradingGeneration,
                  version == overviewGeneration, beSelected == id else { return }
            if beOverviewFailed { beOverviewFailed = false }
            if let o {
                if let old = beOverview, old.free_cash != o.free_cash || old.cash != o.cash
                    || !old.positions.elementsEqual(o.positions, by: { $0.id == $1.id && $0.quantity == $1.quantity })
                    || !old.other_assets.elementsEqual(o.other_assets, by: { $0.id == $1.id && $0.quantity == $1.quantity }) {
                    invalidateConstructorRange()
                }
                if beOverview != o { beOverview = o }
            } else if beOverviewUnsupported || beOverview?.account_id != id { beOverview = nil }
            prefetchConstructorRange()
        } catch {
            guard !Task.isCancelled, !Self.isRequestCancellation(error), owner == sessionGeneration,
                  context == tradingGeneration, version == overviewGeneration, beSelected == id else { return }
            beOverviewFailed = true
            if beOverviewUnsupported || beOverview?.account_id != id { beOverview = nil }
        }
    }

    // MARK: напоминания об офертах, коллах и погашениях


    /// Напоминания показываем отдельным уведомлением, не вставляя их в диалог
    /// и контекст ответа. Прочитанные id хранятся в состоянии этого аккаунта.
    /// Старый сервер без /v1/portfolio/reminders (404) и любые ошибки молча пропускаем.
    func beCheckReminders() async {
        let owner = sessionGeneration, context = tradingGeneration, account = beSelected
        guard let all = try? await call({ try await $0.reminders() }) else { return }
        guard !Task.isCancelled, owner == sessionGeneration, context == tradingGeneration, account == beSelected else { return }
        var shown = seenReminderIDs
        // Сравнение id после await идёт без пауз на главном потоке, поэтому параллельные обновления не задвоят сообщения.
        var fresh: [BReminder] = []
        for r in all where !shown.contains(r.id) && !fresh.contains(where: { $0.id == r.id }) { fresh.append(r) }
        guard !fresh.isEmpty else { return }
        fresh.sort { a, b in
            let x = a.days_left ?? Int.max, y = b.days_left ?? Int.max
            return x != y ? x < y : (a.date ?? "~") < (b.date ?? "~")
        }
        for r in fresh {
            shown.insert(r.id)
        }
        seenReminderIDs = shown
        schedulePersistence()
        let near = fresh[0]
        showPush(title: reminderTitle(near), text: near.text ?? "", open: .chat)
        logAudit("backend_reminders", ["new": fresh.count, "push": near.id])
    }

    private func reminderTitle(_ r: BReminder) -> String {
        if let t = r.title, !t.isEmpty { return t }
        let what: String
        switch r.kind {
        case "put_offer": what = "Оферта"
        case "issuer_call": what = "Досрочное погашение"
        case "maturity": what = "Погашение"
        default: what = "Событие"
        }
        let name = r.name.map { " по \($0)" } ?? ""
        guard let n = r.days_left else { return what + name }
        return what + name + (n <= 0 ? " сегодня" : " через \(n) \(plural(n, ["день", "дня", "дней"]))")
    }

    func beCreateAccount() {
        Task {
            do {
                _ = try await call { try await $0.createAccount(name: "T-Bonds") }
                try await beRefresh(force: true)
                showToast("Счёт открыт")
            } catch { showToast("Не удалось открыть счёт: \(error.localizedDescription)") }
        }
    }

    public func bePayIn(_ amount: Int) {
        guard canFundTradingAccount, amount >= 1, amount <= beMaxPayIn, let id = beSelected else { return }
        Task {
            guard canFundTradingAccount, beSelected == id else { return }
            do {
                try await call { try await $0.payIn(id, rub: amount) }
                try await beRefresh(force: true)
                showToast("Счёт пополнен на \(rub(Double(amount)))")
            } catch { showToast("Не удалось пополнить: \(error.localizedDescription)") }
        }
    }

    func markPendingBasketsStale() {
        for id in Array(beBaskets.keys) where beBaskets[id]?.status == "pending" {
            beBaskets[id]?.status = "stale"
        }
    }

    func saveDeclaration(_ dict: [String: Any]) async throws {
        try await call { try await $0.putDeclaration(dict) }
        _ = try await call { try await $0.confirmDeclaration() }
    }

    func beSyncDeclaration() {
        markPendingBasketsStale()
        guard be.enabled, case .online = beState, let d = decl, let dict = declDict(d) as? [String: Any] else { return }
        Task {
            do {
                try await saveDeclaration(dict)
                logAudit("backend_declaration_saved", ["version": declV])
            } catch {
                logAudit("backend_error", ["op": "put_declaration", "error": error.localizedDescription])
            }
        }
    }

    func beAttachChatFiles(_ sources: [ChatUploadSource]) {
        guard be.enabled, accountUser != nil, !pinLocked else { return }
        let owner = sessionGeneration
        let chatOwner = chatGeneration
        let files = sources.map { source in
            let name = source.filename
            var message = ChatMsg(me: true, text: name)
            message.attachment = BChatAttachment(document_id: "", filename: name,
                mime_type: "", size_bytes: 0, pages: 0, rows: 0)
            beAttachmentUploads.insert(message.id)
            chat.append(message)
            return (message.id, name, source)
        }
        Task {
            for (id, name, source) in files {
                guard owner == sessionGeneration, chatOwner == chatGeneration else { return }
                do {
                    let (data, mime) = try await source.contents()
                    guard owner == sessionGeneration, chatOwner == chatGeneration else { return }
                    let message = try await call { client in
                        try await client.attachToChat(id: id, name: name, mime: mime, data: data)
                    }
                    guard owner == sessionGeneration, chatOwner == chatGeneration else { return }
                    if let index = chat.firstIndex(where: { $0.id == id }) {
                        chat[index] = message.message
                    }
                } catch {
                    guard owner == sessionGeneration, chatOwner == chatGeneration else { return }
                    if let index = chat.firstIndex(where: { $0.id == id }) {
                        switch error {
                        case BackendError.http(404, _): chat[index].attachmentError = "Сервер пока не поддерживает вложения"
                        case BackendError.http(413, _): chat[index].attachmentError = "Файл больше 20 МБ"
                        case BackendError.http(422, let message): chat[index].attachmentError = message
                        default: chat[index].attachmentError = "Не удалось прикрепить файл"
                        }
                    }
                }
                beAttachmentUploads.remove(id)
            }
            beStartNextChat()
        }
    }

    func beChatAttachmentPreview(_ id: UUID) async throws -> URL {
        let reply = try await call { try await $0.chatAttachment(id: id) }
        return try await Task.detached(priority: .utility) {
            guard let data = Data(base64Encoded: reply.content_base64) else { throw URLError(.cannotDecodeContentData) }
            let directory = FileManager.default.temporaryDirectory
                .appendingPathComponent("T-Bonds-Preview", isDirectory: true)
                .appendingPathComponent(UUID().uuidString, isDirectory: true)
            let filename = URL(fileURLWithPath: reply.filename).lastPathComponent
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            let file = directory.appendingPathComponent(filename)
            try data.write(to: file, options: [.atomic, .completeFileProtection])
            return file
        }.value
    }

    private func beStartNextChat() {
        guard !beBusy, beAttachmentUploads.isEmpty, !beQueue.isEmpty else { return }
        beRun(beQueue.removeFirst())
    }

    func beChat(_ text: String) {
        // Пока агент отвечает, новые сообщения встают в очередь и попадают в ленту, когда до них дойдёт черёд.
        if beBusy || !beAttachmentUploads.isEmpty { beQueue.append(text); return }
        beRun(text)
    }

    private func beRun(_ text: String) {
        beBusy = true
        // Не держим подсказку от предыдущего ответа: новый набор должен относиться
        // только к текущей реплике агента.
        beSuggestion = ""
        beStreamText = ""; beStreamStatus = "Анализирую запрос"; beStreamStartedAt = Date()
        let previousOrder = beOrder
        let previousReplies = chat.filter { !$0.me && $0.remote }.count
        var context = beContext.isEmpty
            ? chat.filter { $0.pid == nil && $0.attachment == nil && !$0.text.isEmpty && !$0.script }.suffix(30).map { BContextMsg(role: $0.me ? "user" : "assistant", content: $0.text) }
            : beContext
        context.append(BContextMsg(role: "user", content: text))
        chat.append(ChatMsg(me: true, text: text))
        let history = context.map { ["role": $0.role, "content": $0.content] }
        let owner = sessionGeneration
        let chatOwner = chatGeneration
        Task {
            var refreshAccount = false
            do {
                let r: BChatReply
                do {
                    r = try await call { client in
                        try await client.streamChat(history) { event in
                            guard owner == self.sessionGeneration, chatOwner == self.chatGeneration else { return }
                            if event.type == "text" {
                                self.beStreamText = event.text ?? ""
                            } else if event.type == "status", let status = event.text {
                                let publicStatus = status.trimmingCharacters(in: .whitespacesAndNewlines)
                                self.beStreamStatus = publicStatus.isEmpty || publicStatus.count > 80 ? "Проверяю данные" : publicStatus
                            }
                        }
                    }
                } catch BackendError.http(404, _) {
                    // Compatibility with a custom server that has not been updated yet.
                    r = try await call { try await $0.chat(history) }
                }
                guard chatOwner == chatGeneration else { return }
                let presentation = ToolEventPresentation(r.events)
                let finals = presentation.events
                let events = presentation.summary
                var msg = ChatMsg(me: false, text: r.reply, events: events, table: r.table, remote: true, evts: finals)
                if let b = r.basket {
                    // Новая корзина получает карточку под ответом; уже показанная просто обновляет статус.
                    if b.status == "pending", beBaskets[b.request_id] == nil { msg.basket = b.request_id }
                    beBaskets[b.request_id] = b
                }
                // A background refresh can load the proposal before the stream
                // finishes. Attach by visible chat identity, not cached order state.
                if let o = r.order, ["pending", "failed"].contains(o.status),
                   !chat.contains(where: { $0.order == o.request_id }) {
                    msg.order = o.request_id
                }
                msg.instruction = r.instruction
                msg.rebalance = r.rebalance
                if let plan = r.rebalance, plan.account_id == beSelected {
                    beFeed.removeAll { $0.id == plan.event.id }
                    beFeed.append(plan.event)
                }
                chat.append(msg)
                beStreamText = ""; beStreamStartedAt = nil
                // Each reply carries only the order changed or explicitly recalled in this turn.
                if let order = r.order { beOrder = order }
                if let c = r.context { beContext = c } else { beContext = context + [BContextMsg(role: "assistant", content: r.reply)] }
                beSuggestion = r.suggestion ?? ""
                logAudit("backend_chat", ["events": events.count, "table": r.table != nil, "order": r.order?.status ?? "none",
                                          "basket": r.basket?.status ?? "none"])
                // Only a new submission needs a refresh, and it must not keep chat busy.
                refreshAccount = r.order?.status == "submitted" &&
                    (r.order?.request_id != previousOrder?.request_id || previousOrder?.status != "submitted")
            } catch {
                guard owner == sessionGeneration, chatOwner == chatGeneration else { return }
                // Соединение могло оборваться после сохранения ответа сервером.
                // Читаем результат, не отправляя вопрос повторно.
                let history = error is URLError ? try? await call { try await $0.chatHistory() } : nil
                guard owner == sessionGeneration, chatOwner == chatGeneration else { return }
                let turns = history?.messages.filter { $0.attachment == nil } ?? []
                if let history, turns.filter({ !$0.me }).count > previousReplies,
                   turns.suffix(2).first?.me == true, turns.suffix(2).first?.text == text,
                   turns.last?.me == false {
                    let drafts = chat.filter { beAttachmentUploads.contains($0.id) }
                    chat = history.messages.map(\.message) + drafts.filter { draft in
                        !history.messages.contains { UUID(uuidString: $0.id) == draft.id }
                    }
                    beContext = history.context
                    for message in history.messages { if let basket = message.basket { beBaskets[basket.request_id] = basket } }
                } else {
                    chat.append(ChatMsg(me: false, text: "Не удалось получить ответ. Попробуйте ещё раз."))
                    if case BackendError.http = error {} else { beState = .offline(error.localizedDescription) }
                }
            }
            guard owner == sessionGeneration, chatOwner == chatGeneration else { return }
            beStreamText = ""; beStreamStartedAt = nil
            beBusy = false
            if refreshAccount {
                Task { [weak self] in
                    guard let self, owner == self.sessionGeneration else { return }
                    try? await self.beRefresh(force: true)
                }
            }
            beStartNextChat()
        }
    }

    func beQueueNext(_ i: Int) { guard beQueue.indices.contains(i) else { return }; beQueue.insert(beQueue.remove(at: i), at: 0) }
    func beQueueRemove(_ i: Int) {
        guard beQueue.indices.contains(i) else { return }
        beQueue.remove(at: i)
    }

    func beClearChat() {
        chatGeneration = UUID(); beBusy = true
        beStreamText = ""; beStreamStartedAt = nil
        let owner = sessionGeneration, chatOwner = chatGeneration
        chat.removeAll(); beContext = []; beBaskets = [:]; beQueue = []; beAttachmentUploads = []; chatMenu = "root"
        Task {
            do { try await call { try await $0.clearHistory() } }
            catch { if owner == sessionGeneration { showToast("Не удалось очистить историю на сервере") } }
            guard owner == sessionGeneration, chatOwner == chatGeneration else { return }
            beBusy = false
            beStartNextChat()
        }
    }

    // MARK: модель, счета, выход

    public var modelName: String {
        beModel?.options.first { $0.id == beModel?.selected }?.title ?? "Загрузка…"
    }
    public var tradingModeName: String {
        beTradingMode?.options.first { $0.id == beTradingMode?.selected }?.label ?? "Загрузка…"
    }
    var canChangeAgentPreferences: Bool {
        beOnline && !tradingModeUncertain && !restoringState && !restoringSession && !bePreferencesLoading && !bePreferencesBusy && !beBusy && !busy &&
        !beOrderBusy && beBasketBusy == nil && beFeedBusy == nil
    }

    var canChangeModelPreferences: Bool {
        beOnline && beModel != nil && !restoringState && !restoringSession &&
        !bePreferencesBusy && !beBusy && !busy && !beOrderBusy && beBasketBusy == nil && beFeedBusy == nil
    }

    func beLoadModelPreferences() async {
        guard !beModelPreferencesLoading else { return }
        let owner = sessionGeneration, version = modelPreferenceGeneration
        beModelPreferencesLoading = true
        beModelPreferencesError = nil
        defer { if owner == sessionGeneration { beModelPreferencesLoading = false } }
        do {
            let model = try await call(contextBound: false) { try await $0.model() }
            guard owner == sessionGeneration, version == modelPreferenceGeneration, !Task.isCancelled else { return }
            beModel = model
        } catch is CancellationError {} catch {
            guard owner == sessionGeneration, version == modelPreferenceGeneration, !Task.isCancelled else { return }
            beModelPreferencesError = "Не удалось обновить список моделей. Проверьте соединение и повторите."
        }
    }

    func beLoadTradingPreferences() async {
        guard !bePreferencesLoading else { return }
        let owner = sessionGeneration
        bePreferencesLoading = true
        defer { if owner == sessionGeneration { bePreferencesLoading = false } }
        bePreferencesError = nil
        do {
            let mode = try await call(contextBound: false) { try await $0.tradingMode() }
            let recover = tradingModeUncertain
            let previousMode = beTradingMode?.selected ?? portfolioSnapshotMode
            let changed = previousMode.map { $0 != mode.selected } ?? false
            if changed { clearTradingContext() }
            beTradingMode = mode; tradingModeUncertain = false
            if recover || changed { beState = .online(be.username); try await beRefresh(force: recover) }
        } catch is CancellationError {} catch { bePreferencesError = error.localizedDescription }
    }

    func beSetModel(_ id: String) {
        Task { await beChooseModel(id) }
    }

    func beChooseModel(_ id: String) async {
        guard canChangeModelPreferences, beModel?.selected != id,
              beModel?.options.contains(where: { $0.id == id }) == true else { return }
        let owner = sessionGeneration
        modelPreferenceGeneration = UUID()
        bePreferencesBusy = true; beModelPreferencesError = nil
        defer { if owner == sessionGeneration { bePreferencesBusy = false } }
        do {
            let model = try await call(contextBound: false) { try await $0.setModel(id) }
            modelPreferenceGeneration = UUID()
            beModel = model
            showToast("Модель: \(modelName)")
        } catch is CancellationError {} catch {
            guard owner == sessionGeneration else { return }
            modelPreferenceGeneration = UUID()
            beModelPreferencesError = "Не удалось сменить модель: \(error.localizedDescription)"
        }
    }

    func beChooseTradingMode(_ id: String) async {
        guard canChangeAgentPreferences, beTradingMode?.selected != id,
              beTradingMode?.options.first(where: { $0.id == id })?.enabled == true else { return }
        let owner = sessionGeneration
        bePreferencesBusy = true; bePreferencesError = nil
        do {
            let mode = try await call { try await $0.setTradingMode(id) }
            guard owner == sessionGeneration else { return }
            clearTradingContext()
            beTradingMode = mode
            // Режим уже сохранён. Долгое обновление счетов не должно держать экран
            // в состоянии «Сохраняем…» и создавать впечатление зависшего PUT.
            bePreferencesBusy = false
            showToast("Режим: \(tradingModeName)")
            let refreshContext = tradingGeneration
            do {
                try await beRefresh()
            } catch {
                guard !Self.isRequestCancellation(error) else { return }
                guard owner == sessionGeneration, refreshContext == tradingGeneration else { return }
                beAccountsError = error.localizedDescription
                bePreferencesError = "Режим переключён. Не удалось обновить счета: \(error.localizedDescription)"
            }
        } catch is CancellationError {
            if owner == sessionGeneration { bePreferencesBusy = false }
        } catch {
            guard owner == sessionGeneration else { return }
            bePreferencesBusy = false
            // A lost PUT response does not tell us whether the server switched.
            // Read its actual state; never replay the mutation or keep stale balances.
            clearTradingContext(); beTradingMode = nil; tradingModeUncertain = true
            await beLoadTradingPreferences()
            if tradingModeUncertain {
                bePreferencesError = "Не удалось проверить торговый режим. Обновите его перед продолжением."
            } else {
                bePreferencesError = "Проверьте выбранный режим: ответ на переключение не был получен."
            }
        }
    }

    private func clearTradingContext() {
        cancelAccountRefreshes()
        clearMarketReads()
        tradingGeneration = UUID()
        beSelected = nil; beAccounts = []; bePortfolio = nil; beOverview = nil
        portfolioSnapshotMode = nil
        bePortfolioError = nil; beAccountsError = nil
        beOverviewFailed = false; beOverviewUnsupported = false; beLoaded = false
        beOrder = nil; beEstimate = nil; beEstimateFor = nil; beEstimateError = nil; beEstimateNeedsRebuild = false
        beBaskets = [:]; obBasketID = nil; obBuildNote = nil
        invalidateConstructorRange()
        beFeed = []; beFeedLoaded = false; beFeedCheckedAt = nil; beFeedError = nil
    }

    func beSelectAccount(_ id: String) {
        Task {
            do {
                try await call { try await $0.select(id) }
                clearTradingContext()
                try await beRefresh()
            }
            catch { showToast("Счёт не выбран: \(error.localizedDescription)") }
        }
    }

    func beLogout() { Task { await signOut() } }

    // MARK: заявки

    /// Предварительный расчёт T-Invest: без него кнопка подтверждения недоступна.
    func beEstimateOrder() {
        guard let o = beOrder, ["pending", "failed"].contains(o.status), beEstimateFor != o.request_id else { return }
        beEstimateFor = o.request_id; beEstimate = nil; beEstimateError = nil; beEstimateNeedsRebuild = false
        Task {
            do {
                let value = try await call { try await $0.estimate(o.request_id) }
                guard beOrder?.request_id == o.request_id, beEstimateFor == o.request_id else { return }
                beEstimate = value
            } catch {
                guard beOrder?.request_id == o.request_id, beEstimateFor == o.request_id else { return }
                let failure = Self.orderEstimateFailure(error)
                beEstimateError = failure.text; beEstimateNeedsRebuild = failure.rebuild
            }
        }
    }

    nonisolated static func orderEstimateFailure(_ error: Error) -> (text: String, rebuild: Bool) {
        if case BackendError.http(_, let detail) = error {
            if detail.localizedCaseInsensitiveContains("instrument not found") || detail.localizedCaseInsensitiveContains("пересоздайте заявку") {
                return ("Не удалось подтвердить реквизиты выпуска. Пересоздайте заявку по данным текущего портфеля — новый расчёт появится перед подтверждением.", true)
            }
            if let message = BackendError.readableDetail(detail) {
                return (message, false)
            }
        }
        return ("Не удалось проверить цену и доступное количество. Попробуйте ещё раз. Заявка не отправлена.", false)
    }

    func beRebuildOrder(_ order: BOrder) {
        guard !beBusy, !beOrderBusy, beOrder?.request_id == order.request_id else { return }
        let verb = order.isSell ? "Продай" : "Купи"
        chatSend("\(verb) \(order.quantity) \(plural(order.quantity, ["лот", "лота", "лотов"])) \(order.instrument_name) лимитной заявкой по текущей цене\(order.isSell ? " спроса" : " предложения")")
    }

    func beManualOrder(_ body: [String: Any]) async -> String? {
        do {
            let r = try await call { try await $0.manualOrder(body) }
            beOrder = r.order; beEstimateFor = nil
            showToast("Заявка подготовлена — подтвердите её")
            return nil
        } catch { return error.localizedDescription }
    }

    func beConfirmOrder(_ requestID: String) {
        guard !beOrderBusy else { return }
        guard let o = beOrder, o.request_id == requestID, o.account_id == beSelected,
              ["pending", "failed"].contains(o.status),
              beEstimateFor == requestID, beEstimate != nil else {
            showToast("Заявка изменилась. Проверьте текущую карточку перед подтверждением.")
            return
        }
        beOrderBusy = true
        Task {
            defer { beOrderBusy = false }
            do {
                let r = try await call { try await $0.confirm(o.request_id) }
                if beOrder?.request_id == requestID {
                    beOrder = r.order
                    beEstimateFor = nil
                }
                if let err = r.error {
                    chat.append(ChatMsg(me: false, text: "Заявка не отправлена: \(err)"))
                    // Карточка не должна зависнуть на «Проверяю цену…»: пересчитываем, чтобы можно было повторить или отменить.
                    if beOrder?.request_id == requestID { beEstimateOrder() }
                } else {
                    chat.append(ChatMsg(me: false, text: "\(o.directionText): заявка отправлена — \(o.instrument_name), \(o.quantity) \(plural(o.quantity, ["лот", "лота", "лотов"])), цена \(o.priceText)."))
                    UINotificationFeedbackGenerator().notificationOccurred(.success)
                }
                logAudit("backend_order_confirm", ["request_id": o.request_id, "status": r.order?.status ?? "?"])
                try? await beRefresh(force: true)
            } catch { showToast("Не удалось отправить: \(error.localizedDescription)") }
        }
    }

    func beCancelOrder(_ requestID: String) {
        guard !beOrderBusy, beOrder?.request_id == requestID else { return }
        Task {
            do {
                let result = try await call { try await $0.cancel(requestID) }
                if beOrder?.request_id == requestID { beOrder = result.order }
            }
            catch { showToast(error.localizedDescription) }
        }
    }

    // MARK: корзина облигаций

    func beConfirmBasket(_ id: String) {
        Task { await beConfirmBasketNow(id) }
    }

    /// Отправляет подтверждённую корзину и дожидается ответа сервера. `quiet` — без сообщения об успехе:
    /// его показывает экран результата. Возвращает true, когда сервер ответил и результат известен.
    @discardableResult
    func beConfirmBasketNow(_ id: String, quiet: Bool = false) async -> Bool {
        guard beBasketBusy == nil, let b = beBaskets[id], ["pending", "partial", "failed"].contains(b.status ?? "pending") else { return false }
        beBasketBusy = id
        beBaskets[id]?.status = "submitting"
        defer { beBasketBusy = nil }
        do {
            let r = try await call { try await $0.confirmBasket(id) }
            if let r { beBaskets[id] = r } else { beBaskets[id] = b }
            let legs = r?.legs ?? []
            let sent = legs.filter { $0.status == "submitted" }.count
            if sent > 0 { basketSentAt = Date() }
            switch r?.status {
            case "submitted":
                if !quiet { showToast("Заявки отправлены") }
                UINotificationFeedbackGenerator().notificationOccurred(.success)
            case "partial":
                if !quiet { showToast("Отправлено \(sent) из \(legs.count) заявок") }
                UINotificationFeedbackGenerator().notificationOccurred(.warning)
            default:
                if !quiet { showToast("Корзина не отправлена") }
                UINotificationFeedbackGenerator().notificationOccurred(.error)
            }
            logAudit("backend_basket_confirm", ["request_id": id, "status": r?.status ?? "?", "submitted": sent, "legs": legs.count])
            // Счёт обновляется следом: экран результата его не ждёт.
            Task { try? await beRefresh(force: true) }
            return r != nil
        } catch BackendError.http(409, let message) where message.hasPrefix("Инвестиционный профиль изменился") {
            beBaskets[id] = b
            beBaskets[id]?.status = "stale"
            showToast(message)
        } catch {
            beBaskets[id] = b
            if case BackendError.http(let status, _) = error, (500...599).contains(status) {
                showToast("Не удалось уточнить результат. Проверьте активные заявки перед повтором.")
            } else {
                showToast(error.localizedDescription)
            }
        }
        return false
    }

    func beCancelBasket(_ id: String) {
        guard beBasketBusy == nil, beBaskets[id] != nil else { return }
        beBasketBusy = id
        Task {
            defer { beBasketBusy = nil }
            do {
                let r = try await call { try await $0.cancelBasket(id) }
                if let r { beBaskets[id] = r } else { beBaskets[id]?.status = "cancelled" }
                logAudit("backend_basket_cancel", ["request_id": id, "status": beBaskets[id]?.status ?? "?"])
            } catch { showToast(error.localizedDescription) }
        }
    }
}
