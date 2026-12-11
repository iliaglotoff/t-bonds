import Foundation

// Лента агента (наблюдение за портфелем) и поручения агенту.
extension AppStore {
    /// Название инвестиционного профиля клиента для экранов хозяина; nil — профиль не определён.
    public var profileName: String? { decl?.kind?.name }
    public var investorQualificationName: String { decl?.qualified_investor == true ? "Квалифицированный" : "Неквалифицированный" }

    /// Предложения, которые ждут решения клиента.
    var feedPending: [BAgentEvent] { beFeed.filter { $0.status == "new" && !($0.actions ?? []).isEmpty } }

    private static let seenEventsKey = "agent.feed.seen"
    private var seenEvents: Set<String> {
        get { Set(UserDefaults.standard.stringArray(forKey: Self.seenEventsKey) ?? []) }
        set { UserDefaults.standard.set(Array(newValue.suffix(300)), forKey: Self.seenEventsKey) }
    }

    /// Читает ленту с сервера. О новых событиях сообщает уведомлением: нажатие открывает ленту в портфеле.
    /// Пока лента не прочитана ни разу, причина неудачи остаётся в beFeedError.
    /// reconnect — клиент нажал «Повторить»: сначала восстанавливаем связь, потерянную при запуске.
    func beLoadFeed(reconnect: Bool = false) async {
        if reconnect {
            if !beFeedLoaded { beFeedError = nil }
            if case .offline = beState {
                await beConnect()
                if beFeedLoaded { return }   // связь вернулась, и обновление счёта уже прочитало ленту
            }
        }
        guard beOnline else {
            if !beFeedLoaded, case .offline(let reason) = beState { beFeedError = reason }
            return
        }
        guard beSelected != nil else {
            if !beFeedLoaded { beFeedError = "Сначала откройте счёт в настройках." }
            return
        }
        let owner = sessionGeneration, context = tradingGeneration, account = beSelected
        do {
            let f = try await call({ try await $0.agentFeed() })
            guard !Task.isCancelled, owner == sessionGeneration, context == tradingGeneration, account == beSelected else { return }
            applyFeed(f)
        } catch {
            guard !beFeedLoaded, !Self.feedCancelled(error), owner == sessionGeneration, account == beSelected else { return }
            beFeedError = error.localizedDescription
        }
    }

    /// Архив новостей эмитентов. Данные публичные и от счёта не зависят, поэтому при смене счёта не сбрасываются.
    /// Сервер без архива или обрыв связи блок не показывают: прежний список остаётся на экране.
    func beLoadNewsArchive() async {
        guard beOnline else { return }
        let owner = sessionGeneration
        guard let archive = try? await call(contextBound: false, { try await $0.newsArchive() }),
              !Task.isCancelled, owner == sessionGeneration else { return }
        if archive != beNewsArchive { beNewsArchive = archive }
    }

    /// Просит сервер проверить портфель сейчас (после смены профиля или по жесту обновления).
    /// false — проверка не прошла: связи нет или сервер не прочитал счёт.
    @discardableResult func beCheckAgent() async -> Bool {
        guard beOnline, beSelected != nil else { return false }
        guard let f = try? await call({ try await $0.agentCheck() }) else { return false }
        applyFeed(f)
        return true
    }

    private static func feedCancelled(_ error: Error) -> Bool {
        if error is CancellationError { return true }
        let value = error as NSError
        return value.domain == NSURLErrorDomain && value.code == NSURLErrorCancelled
    }

    private func applyFeed(_ f: BAgentFeed) {
        beFeed = f.events
        beFeedError = nil
        beFeedCheckedAt = f.checked_at
        let first = !beFeedLoaded
        beFeedLoaded = true
        var seen = seenEvents
        let unseen = f.events.filter { !seen.contains($0.id) && ["new", "info"].contains($0.status ?? "") }
        guard !unseen.isEmpty else { return }
        unseen.forEach { seen.insert($0.id) }
        seenEvents = seen
        // Предложение вложить деньги, которые клиент только что потратил на портфель, не уводит его с «Деталей».
        let fresh = unseen.filter { !Self.spentOffer($0, sentAt: basketSentAt) }
        guard !fresh.isEmpty else { return }
        // При первом чтении после установки не засыпаем клиента старыми событиями: показываем одно, самое важное.
        guard let top = fresh.first(where: { $0.status == "new" }) ?? (first ? nil : fresh.first) else { return }
        portfolioTab = "Мониторинг"
        showPush(title: top.title ?? "T-Bonds", text: top.text ?? "", open: .sandboxPortfolio)
        logAudit("agent_feed", ["new": fresh.count, "push": top.id])
    }

    /// Предложение потратить свободные деньги, посчитанное до покупки портфеля или сразу после неё, пока счёт
    /// ещё не обновился. Ручной тест 3 декабря 2026: после покупки приложение само открыло «Мониторинг»
    /// с «Свободно 11 985 ₽ — купить…», хотя эти деньги только что ушли на портфель.
    nonisolated static func spentOffer(_ event: BAgentEvent, sentAt: Date?, grace: TimeInterval = 120) -> Bool {
        guard let sentAt, ["cash", "gov_share"].contains(event.kind ?? "") else { return false }
        guard let created = MonitoringText.date(event.created_at) else { return true }
        return created <= sentAt.addingTimeInterval(grace)
    }

    /// Клиент подтвердил предложение агента: сервер отправляет заявки.
    func beConfirmEvent(_ id: String) {
        guard beFeedBusy == nil else { showToast("Дождитесь отправки предыдущего предложения"); return }
        beFeedBusy = id
        let owner = sessionGeneration
        Task {
            defer { beFeedBusy = nil }
            do {
                if let e = try await call({ try await $0.agentConfirm(id) }) {
                    guard owner == sessionGeneration else { return }
                    applyChatEvent(e)
                }
                logAudit("agent_event_confirmed", ["id": id])
                // The transaction has completed. Slow account analytics must not
                // keep the next proposal silently locked after this card is done.
                Task { [weak self] in
                    guard let self, owner == self.sessionGeneration else { return }
                    try? await self.beRefresh(force: true)
                }
            } catch { showToast("Не удалось отправить: \(error.localizedDescription)") }
        }
    }

    func beDismissEvent(_ id: String) {
        guard beFeedBusy == nil else { return }
        beFeedBusy = id
        let owner = sessionGeneration
        Task {
            defer { beFeedBusy = nil }
            do {
                if let e = try await call({ try await $0.agentDismiss(id) }) {
                    guard owner == sessionGeneration else { return }
                    applyChatEvent(e)
                }
            } catch { showToast("Не удалось отклонить: \(error.localizedDescription)") }
        }
    }

    private func applyChatEvent(_ event: BAgentEvent) {
        beFeed.removeAll { $0.id == event.id }
        beFeed.append(event)
        for i in chat.indices where chat[i].rebalance?.account_id == beSelected && chat[i].rebalance?.event.id == event.id {
            chat[i].rebalance?.event = event
        }
    }

    /// Клиент подтверждает профиль, который агент изменил в чате.
    func profileConfirmDraft() {
        guard var d = decl else { return }
        d.confirmed = true; decl = d; draft = d
        guard beOnline else { return }
        Task {
            do {
                if let v = try await call({ try await $0.confirmDeclaration() }), let fresh = Self.declFromServer(v) { decl = fresh; draft = fresh }
                showToast("Профиль подтверждён")
            } catch { showToast("Не удалось подтвердить: \(error.localizedDescription)") }
        }
    }

    // MARK: поручения

    /// Клиент нажал «Сохранить» в карточке поручения: только теперь оно попадает в профиль.
    func profileSaveInstruction(_ messageID: UUID) {
        guard let i = chat.firstIndex(where: { $0.id == messageID }), let card = chat[i].instruction, chat[i].instructionState == nil else { return }
        guard beOnline else { showToast("Нет связи с сервером"); return }
        chat[i].instructionState = "saving"
        Task {
            do {
                if let v = try await call({ try await $0.addInstruction(card) }), let fresh = Self.declFromServer(v) { decl = fresh; draft = fresh }
                setInstructionState(messageID, "saved")
                logAudit("profile_instruction_added", ["kind": card.kind, "text": card.text])
                // Поручение могло изменить профиль: сервер сверяет с ним счёт, новые события подтянутся в ленту.
                try? await Task.sleep(nanoseconds: 4_000_000_000)
                await beLoadFeed()
            } catch {
                setInstructionState(messageID, nil)
                showToast("Не удалось сохранить поручение: \(error.localizedDescription)")
            }
        }
    }

    func profileCancelInstruction(_ messageID: UUID) { setInstructionState(messageID, "cancelled") }

    private func setInstructionState(_ messageID: UUID, _ state: String?) {
        if let i = chat.firstIndex(where: { $0.id == messageID }) { chat[i].instructionState = state }
    }

    /// Открывает чат из профиля с выбранным вопросом.
    func openProfileChat(_ text: String = "") {
        chatDraft = text
        if text.isEmpty { chatFocusRequest = true }
        openAgentChat()
    }

    /// Доходность портфеля выбранного счёта для прогноза целей. Запрашивается заранее, пока клиент смотрит портфель.
    func loadPortfolioYield() async {
        guard let id = beSelected else { return }
        let state = AnyHashable(overviewGeneration)
        guard portfolioYieldAsked[id] != state else { return }
        portfolioYieldAsked[id] = state
        let fresh = try? await call(contextBound: false) { try await $0.portfolioYield(id) }
        if let fresh { portfolioYields[id] = fresh } else { portfolioYieldAsked[id] = nil }   // не получилось — спросим при следующем открытии
        portfolioYieldChecked.insert(id)
    }

    /// Чат с пустым полем и открытой клавиатурой: клиент пишет свой вопрос.
    func askOwnQuestion() { openProfileChat() }

    func profileRemoveInstruction(_ id: String) {
        guard var d = decl else { return }
        d.instructions = (d.instructions ?? []).filter { $0.id != id }
        decl = d; draft = d
        guard beOnline else { return }
        Task {
            do {
                if let v = try await call({ try await $0.removeInstruction(id) }), let fresh = Self.declFromServer(v) { decl = fresh; draft = fresh }
            } catch { showToast("Не удалось отменить поручение: \(error.localizedDescription)") }
        }
    }
}
