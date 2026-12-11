import SwiftUI
import Combine
import CryptoKit
import Security

public struct BUser: Codable, Equatable {
    public let id: String
    public let username: String
}

struct SavedSession: Codable { let user: BUser; let token: String }

enum SessionVault {
    static func query(_ server: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: "com.tbonds.app.session",
         kSecAttrAccount as String: server.trimmingCharacters(in: CharacterSet(charactersIn: "/"))]
    }
    static func load(server: String) -> SavedSession? {
        var q = query(server)
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var value: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &value) == errSecSuccess, let data = value as? Data else { return nil }
        return try? JSONDecoder().decode(SavedSession.self, from: data)
    }
    static func save(_ session: SavedSession, server: String) throws {
        let attributes: [String: Any] = [kSecValueData as String: try JSONEncoder().encode(session),
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly]
        var result = SecItemUpdate(query(server) as CFDictionary, attributes as CFDictionary)
        if result == errSecItemNotFound {
            result = SecItemAdd(query(server).merging(attributes) { _, new in new } as CFDictionary, nil)
        }
        guard result == errSecSuccess else {
            throw NSError(domain: NSOSStatusErrorDomain, code: Int(result), userInfo: [NSLocalizedDescriptionKey: "Не удалось сохранить сессию на устройстве"])
        }
    }
    static func remove(server: String) { SecItemDelete(query(server) as CFDictionary) }
}

struct AppSnapshot: Codable {
    var version = 1
    var savedAt = Date()
    var market: Market
    var decl: Decl?
    var draft: Decl
    var declV: Int
    var account: Account?
    var onboarding: ObState
    var transcript: [ChatMsg]
    var proposals: [Proposal]
    var journal: [JEntry]
    var chat: [ChatMsg]
    var audit: [AuditRec]
    var context: [BContextMsg]
    var baskets: [String: BBasket]
    var selected: String?
    var accounts: [BAccount]
    var portfolio: BPortfolio?
    var order: BOrder?
    var suggestion: String
    var reminderIDs: Set<String>
    var host: Data?
    var paused: Bool? = nil
    var greetingTime: String? = nil
    /// Инвестиционные цели: квартира, машина, путешествие. У старых снимков поля нет.
    var goals: [InvestGoal]? = nil
    var portfolioMode: String? = nil
}

struct SavedChatMessage: Decodable {
    let id: String
    let me: Bool
    let text: String
    let created_at: Double
    var order_id: String? = nil
    var events: [BEvent]? = nil
    var table: BTable? = nil
    var basket: BBasket? = nil
    var instruction: BInstructionCard? = nil
    var rebalance: BRebalancePlan? = nil
    var attachment: BChatAttachment? = nil
    var message: ChatMsg {
        let presentation = ToolEventPresentation(events ?? [])
        var result = ChatMsg(me: me, text: text, events: presentation.summary, table: table, remote: !me, evts: presentation.events,
                       time: ChatMsg.clock(Date(timeIntervalSince1970: created_at)), at: Date(timeIntervalSince1970: created_at),
                       basket: basket?.request_id)
        if let stableID = UUID(uuidString: id) { result.id = stableID }
        result.order = order_id
        result.instruction = instruction
        result.rebalance = rebalance
        result.attachment = attachment
        return result
    }
}

extension AppStore {
    func installPersistenceObservers() {
        let changes: [AnyPublisher<Void, Never>] = [
            $paused.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $goals.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $chat.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $acc.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $decl.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $draft.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $ob.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $props.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $journal.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $audit.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $market.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $beContext.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $beBaskets.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $beSelected.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $beAccounts.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $bePortfolio.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $beOrder.dropFirst().map { _ in () }.eraseToAnyPublisher(),
            $beSuggestion.dropFirst().map { _ in () }.eraseToAnyPublisher()
        ]
        Publishers.MergeMany(changes).sink { [weak self] in
            guard let self, !self.restoringState else { return }
            self.stateMutationVersion += 1; self.schedulePersistence()
        }.store(in: &persistenceSubscriptions)
    }

    func snapshotURL(_ user: BUser) throws -> URL {
        let key = SHA256.hash(data: Data(((authenticatedServer ?? be.baseURL) + "|" + user.id).utf8)).map { String(format: "%02x", $0) }.joined()
        let directory = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true).appendingPathComponent("TBonds/Profiles")
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        var values = URLResourceValues(); values.isExcludedFromBackup = true
        var mutable = directory; try mutable.setResourceValues(values)
        return directory.appendingPathComponent(key + ".json")
    }

    func snapshot() -> AppSnapshot {
        AppSnapshot(market: market, decl: decl, draft: draft, declV: declV, account: acc, onboarding: ob,
                    transcript: transcript, proposals: props, journal: journal, chat: chat, audit: audit,
                    context: beContext, baskets: beBaskets, selected: beSelected, accounts: beAccounts,
                    portfolio: bePortfolio, order: beOrder, suggestion: beSuggestion,
                    reminderIDs: seenReminderIDs, host: host.exportState(), paused: paused, greetingTime: greetTime,
                    goals: goals, portfolioMode: portfolioSnapshotMode)
    }

    func apply(_ state: AppSnapshot) {
        market = state.market; decl = state.decl; draft = state.draft; declV = state.declV; acc = state.account
        ob = state.onboarding; ob.typing = false; transcript = state.transcript; props = state.proposals
        journal = state.journal; chat = state.chat; audit = state.audit; beContext = state.context
        beBaskets = state.baskets; beSelected = state.selected; beAccounts = state.accounts
        portfolioSnapshotMode = state.portfolioMode
        bePortfolio = state.portfolio; beOrder = state.order; beSuggestion = state.suggestion
        seenReminderIDs = state.reminderIDs
        if let savedHost = state.host { host.restoreState(savedHost) }
        paused = state.paused ?? false; greetTime = state.greetingTime ?? ChatMsg.clock(); goals = state.goals ?? []
        pid = max(140, proposalsIDsMaximum())
    }

    private func proposalsIDsMaximum() -> Int { props.compactMap { Int($0.id) }.max() ?? 140 }

    public func schedulePersistence() {
        guard accountUser != nil, !restoringState else { return }
        persistenceTask?.cancel()
        let owner = sessionGeneration
        persistenceTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 250_000_000)
            guard !Task.isCancelled, let self, owner == self.sessionGeneration else { return }
            self.persistenceTask = nil
            await self.persistState()
        }
    }

    public func persistState() async {
        guard let user = accountUser, !restoringState else { return }
        let owner = sessionGeneration
        let state = snapshot()
        do {
            try JSONEncoder().encode(state).write(to: snapshotURL(user), options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        } catch { syncError = "Не удалось сохранить состояние на устройстве" }
        guard beOnline, !stateConflict, sessionSyncTask == nil else { return }
        if stateSyncInFlight { needsStateSync = true; return }
        stateSyncInFlight = true; needsStateSync = false
        defer {
            if owner == sessionGeneration {
                stateSyncInFlight = false
                if needsStateSync { schedulePersistence() }
            }
        }
        do {
            let next = try await call(contextBound: false) { try await $0.saveProfile(state, revision: stateRevision) }
            stateRevision = next; syncError = nil
        } catch BackendError.http(409, _) {
            guard owner == sessionGeneration else { return }
            stateConflict = true
            syncError = "Состояние изменилось на другом устройстве. Обновите данные в настройках."
        } catch {
            guard owner == sessionGeneration else { return }
            syncError = "Состояние сохранено на устройстве. Синхронизация с сервером пока недоступна."
        }
    }

    public func refreshSavedState() async {
        guard let user = accountUser else { return }
        restoringState = true
        defer { restoringState = false }
        do {
            let remote = try await call { try await $0.profileState() }
            stateRevision = remote.revision; stateConflict = false
            if let state = remote.state { apply(state) }
            try await restoreChatHistory()
            syncError = nil
            if let state = remote.state { try? JSONEncoder().encode(state).write(to: snapshotURL(user), options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication]) }
        } catch { syncError = "Не удалось восстановить данные с сервера: \(error.localizedDescription)" }
    }

    private func restoreChatHistory() async throws {
        let history = try await call { try await $0.chatHistory() }
        if !history.messages.isEmpty || (history.revision ?? 0) > 0 {
            chat = history.messages.map(\.message)
            beContext = history.context
            for message in history.messages { if let basket = message.basket { beBaskets[basket.request_id] = basket } }
        }
    }

    public func authenticate(username: String, password: String, register: Bool) async throws {
        let result = try await BackendClient(config: be).authenticate(username: username, password: password, register: register)
        try SessionVault.save(SavedSession(user: result.user, token: result.token), server: be.baseURL)
        PINVault.remove(server: be.baseURL, user: result.user)
        await activate(SavedSession(user: result.user, token: result.token))
    }

    public func restoreSession() async {
        guard restoringSession else { return }
        if let saved = SessionVault.load(server: be.baseURL) { await activate(saved); return }
        if be.baseURL == BackendConfig.defaultBaseURL,
           let saved = SessionVault.load(server: BackendConfig.legacyBaseURL) {
            try? SessionVault.save(saved, server: be.baseURL)
            await activate(saved); return
        }
        // Preserve a valid existing user's session when upgrading from UserDefaults.
        if !be.token.isEmpty {
            do {
                let user = try await BackendClient(config: be).me()
                let saved = SavedSession(user: user, token: be.token)
                try SessionVault.save(saved, server: be.baseURL)
                await activate(saved); return
            } catch { be.token = ""; be.save() }
        }
        restoringSession = false
    }

    private func activate(_ saved: SavedSession) async {
        cancelAccountRefreshes()
        clearMarketReads()
        restoringState = true
        cancelBiometrics(); biometricAttempted = false; biometricKind = .none
        sessionSyncTask?.cancel(); sessionSyncTask = nil
        sessionGeneration = UUID(); stateRevision = 0; stateConflict = false; stateSyncInFlight = false
        reset(); host.restoreState(nil); beState = .unknown
        portfolioSnapshotMode = nil
        authenticatedServer = be.baseURL
        be.token = saved.token; be.username = saved.user.username; be.enabled = true; be.save()
        let owner = sessionGeneration
        let local = await Self.readSnapshot(at: try? snapshotURL(saved.user))
        guard owner == sessionGeneration else { return }
        accountUser = saved.user
        if let local { apply(local) }
        let pin = PINVault.load(server: be.baseURL, user: saved.user)
        pinNeedsSetup = pin == nil; pinRetryAt = pin?.retryAt; pinError = nil; pinLocked = true
        restoringState = false; restoringSession = false
    }

    public func resumeSession() async {
        guard !pinLocked, accountUser != nil, sessionSyncTask == nil else { return }
        await beConnect()
    }

    private nonisolated static func readSnapshot(at url: URL?) async -> AppSnapshot? {
        guard let url, let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONDecoder().decode(AppSnapshot.self, from: data)
    }

    private nonisolated static func snapshotDate(at url: URL?) async -> Date? {
        struct Header: Decodable { let savedAt: Date }
        guard let url, let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONDecoder().decode(Header.self, from: data).savedAt
    }

    /// Unlock locally first. Fetch server state without hiding the interface or overwriting edits made during the fetch.
    func startSessionSync() {
        guard sessionSyncTask == nil, accountUser != nil, !be.token.isEmpty else { return }
        let owner = sessionGeneration
        let version = stateMutationVersion
        let chatVersion = chatGeneration
        let chatIDs = chat.map(\.id)
        let localURL = try? snapshotURL(accountUser!)
        sessionSyncTask = Task { [weak self] in
            guard let self else { return }
            defer {
                if owner == self.sessionGeneration { self.sessionSyncTask = nil; self.schedulePersistence() }
            }
            do {
                async let savedAt = Self.snapshotDate(at: localURL)
                let historyContext = self.tradingGeneration
                async let chatHistory = self.call { try await $0.chatHistory() }
                let remote = try await self.call { try await $0.profileState() }
                let localDate = await savedAt
                guard owner == self.sessionGeneration else { return }
                self.stateRevision = remote.revision
                self.stateConflict = false
                if self.stateMutationVersion == version, let state = remote.state,
                   localDate == nil || state.savedAt > localDate! {
                    self.restoringState = true; self.apply(state); self.restoringState = false
                }
                let expectedChatIDs = self.stateMutationVersion == version ? self.chat.map(\.id) : chatIDs
                async let connection: Void = self.beConnect()
                if let history = try? await chatHistory, owner == self.sessionGeneration, historyContext == self.tradingGeneration,
                   !self.beBusy, self.beAttachmentUploads.isEmpty, self.chatGeneration == chatVersion, self.chat.map(\.id) == expectedChatIDs,
                   !history.messages.isEmpty || (history.revision ?? 0) > 0 {
                    self.restoringState = true
                    self.chat = history.messages.map(\.message); self.beContext = history.context
                    for message in history.messages { if let basket = message.basket { self.beBaskets[basket.request_id] = basket } }
                    self.restoringState = false
                }
                await connection
            } catch {
                if owner == self.sessionGeneration, self.accountUser != nil { self.beState = .offline(error.localizedDescription) }
            }
        }
    }

    func invalidateSession() {
        cancelAccountRefreshes()
        clearMarketReads()
        cancelBiometrics(); biometricAttempted = false; biometricKind = .none
        persistenceTask?.cancel(); sessionSyncTask?.cancel(); sessionSyncTask = nil
        sessionGeneration = UUID(); chatGeneration = UUID(); restoringState = true
        profileSaving = false; profileSaveError = nil; profileRetake = false
        pinLocked = true; pinNeedsSetup = false; pinError = nil; pinRetryAt = nil
        SessionVault.remove(server: authenticatedServer ?? be.baseURL)
        authenticatedServer = nil
        be.token = ""; be.save(); accountUser = nil; restoringSession = false
        stateRevision = 0; stateSyncInFlight = false; needsStateSync = false; stateConflict = false; syncError = nil
        reset(); host.restoreState(nil)
        beState = .unknown; beAccounts = []; beSelected = nil; bePortfolio = nil; beOrder = nil; beModel = nil
        portfolioSnapshotMode = nil
        beOverview = nil; beOverviewUnsupported = false; beOverviewFailed = false
        taxesCache.invalidate(); lastTaxes = nil   // налоги прежнего клиента не остаются в памяти
        tradingGeneration = UUID(); tradingModeUncertain = false; beTradingMode = nil; bePreferencesBusy = false; bePreferencesLoading = false; bePreferencesError = nil
        modelPreferenceGeneration = UUID(); beModelPreferencesLoading = false; beModelPreferencesError = nil
        beBaskets = [:]; beContext = []; beQueue = []; beAttachmentUploads = []; beSuggestion = ""; seenReminderIDs = []
        beBusy = false; beStreamText = ""; beStreamStartedAt = nil
        beOrderBusy = false; beBasketBusy = nil; beAccountsError = nil; bePortfolioError = nil; beLoaded = false
        beEstimate = nil; beEstimateFor = nil; beEstimateError = nil; beEstimateNeedsRebuild = false
        restoringState = false
    }

    public func signOut() async {
        await persistState()
        var config = be
        config.baseURL = authenticatedServer ?? be.baseURL
        let oldClient = BackendClient(config: config)
        invalidateSession()
        try? await oldClient.logout()
    }
}
