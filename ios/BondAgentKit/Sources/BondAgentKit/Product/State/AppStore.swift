import SwiftUI
import UIKit
import Combine

enum ObRoute: Hashable { case result, rules, fund, proposal, exec }
/// С чего начинается настройка: с анкеты или сразу со сбора портфеля по готовому профилю.
enum ObStart { case quiz, fund }
enum PropStatus: Codable { case new, done, rejected }
enum PropKind: Codable { case down, reinv }

public struct Account: Codable { public var hold: [Holding]; var cash: Double; public var dep: Double }
struct ReinvCalc: Codable {
    let bid: String, q: Int, spent, cashBefore, cashAfter: Double
    let before, after: Metrics
    let nh: [Holding], orders: [Order], chk: [Check]
}
public struct Proposal: Identifiable, Codable {
    public let id: String
    let kind: PropKind
    var status: PropStatus = .new
    let ts: String
    /// Когда пришло событие: дата в тексте решения и в пресс-релизе.
    var at = Date()
    var target = "", old = "", neu = "", agency = "АКРА"
    var cands: [String] = []
    var sel = ""
    var calc: SwitchCalc? = nil
    var reinv: ReinvCalc? = nil
}
// Older saved profiles predate the event date; keep them readable after upgrading.
extension Proposal {
    enum CodingKeys: String, CodingKey { case id, kind, status, ts, at, target, old, neu, agency, cands, sel, calc, reinv }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id); kind = try c.decode(PropKind.self, forKey: .kind)
        status = try c.decodeIfPresent(PropStatus.self, forKey: .status) ?? .new
        ts = try c.decode(String.self, forKey: .ts)
        at = try c.decodeIfPresent(Date.self, forKey: .at) ?? Date()
        target = try c.decodeIfPresent(String.self, forKey: .target) ?? ""
        old = try c.decodeIfPresent(String.self, forKey: .old) ?? ""
        neu = try c.decodeIfPresent(String.self, forKey: .neu) ?? ""
        agency = try c.decodeIfPresent(String.self, forKey: .agency) ?? "АКРА"
        cands = try c.decodeIfPresent([String].self, forKey: .cands) ?? []
        sel = try c.decodeIfPresent(String.self, forKey: .sel) ?? ""
        calc = try c.decodeIfPresent(SwitchCalc.self, forKey: .calc)
        reinv = try c.decodeIfPresent(ReinvCalc.self, forKey: .reinv)
    }
}
struct JEntry: Identifiable, Codable { var id = UUID(); let ts: String; let tag: String; let text: String; let pid: String? }
struct ChatMsg: Identifiable, Codable { var id = UUID(); let me: Bool; let text: String; var pid: String? = nil; var events: [String] = []; var table: BTable? = nil; var remote = false; var evts: [BEvent] = []
    /// Время отправки, как в мессенджере.
    var attachment: BChatAttachment? = nil
    var attachmentError: String? = nil
    var time: String = ChatMsg.clock()
    /// Когда сообщение появилось: по нему чат ставит разделители дней, а список чатов — «вчера» или дату.
    /// У сообщений из старых снимков даты нет.
    var at: Date? = Date()
    /// Сообщение из сценария быстрых ответов: в контекст модели не попадает.
    var script = false
    /// Числа в ответе посчитаны расчётным ядром.
    var core = false
    var title: String? = nil
    var link: ChatLink? = nil
    /// request_id корзины облигаций, карточка которой стоит под сообщением.
    var basket: String? = nil
    /// Заявка, подготовленная агентом в этом ответе: под сообщением карточка с кнопкой «Подтвердить».
    var order: String? = nil
    /// Поручение, понятое агентом из сообщения клиента, и что клиент с ним сделал: saved или cancelled.
    var instruction: BInstructionCard? = nil
    var instructionState: String? = nil
    var rebalance: BRebalancePlan? = nil
    private static let timeFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.timeZone = .autoupdatingCurrent
        // Без фиксированной локали iOS подменяет HH:mm на «1:16 PM», если на телефоне 12-часовой формат.
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "HH:mm"
        return formatter
    }()

    static func clock(_ date: Date = Date()) -> String { timeFormatter.string(from: date) }

    /// Время из старых снимков могло сохраниться как «1:16 PM»: показываем его в 24-часовом виде.
    static func displayTime(_ raw: String) -> String {
        let parts = raw.uppercased().split(separator: " ")
        guard parts.count == 2, let meridiem = parts.last, meridiem == "AM" || meridiem == "PM" else { return raw }
        let hm = parts[0].split(separator: ":")
        guard hm.count == 2, var hour = Int(hm[0]), let minute = Int(hm[1]), (1...12).contains(hour), (0..<60).contains(minute) else { return raw }
        if meridiem == "AM" { hour = hour == 12 ? 0 : hour } else { hour = hour == 12 ? 12 : hour + 12 }
        return String(format: "%02d:%02d", hour, minute)
    }

    /// Время под сообщением.
    var shownTime: String { at.map { ChatMsg.clock($0) } ?? ChatMsg.displayTime(time) }

    /// Подпись в списке чатов, как в мессенджере: время сегодняшнего сообщения, «вчера» или дата.
    static func listDate(_ m: ChatMsg, now: Date = Date(), calendar: Calendar = .current) -> String {
        guard let at = m.at else { return m.shownTime }
        if calendar.isDate(at, inSameDayAs: now) { return clock(at) }
        if let yesterday = calendar.date(byAdding: .day, value: -1, to: now), calendar.isDate(at, inSameDayAs: yesterday) { return "вчера" }
        let sameYear = calendar.component(.year, from: at) == calendar.component(.year, from: now)
        return ruDate(at, sameYear ? "d MMM" : "d MMM yyyy")
    }
}
/// Ссылка-действие внизу сообщения агента.
enum ChatLink: Equatable, Codable {
    case onboarding, account, orders, product, decision(String)
    /// Быстрый ответ: текст уходит агенту как сообщение клиента.
    case ask(String)
    var label: String {
        switch self {
        case .ask(let t): return "💬 \(t)"
        case .onboarding: return "🧭 Настроить портфель"
        case .account: return "💼 Открыть портфель"
        case .orders: return "📋 Активные заявки"
        case .product: return "📈 О стратегии агента"
        case .decision(let id): return "📋 Открыть решение № \(id)"
        }
    }
}
enum BackendState: Equatable { case unknown, connecting, online(String), offline(String), disabled }
public struct AuditRec: Identifiable, Codable { public var id = UUID(); public let ts: String; public let action: String; public let json: String }
enum ExecSt { case queued, partial, filled }
struct ExecOrder: Identifiable { var id = UUID(); let order: Order; var st: ExecSt = .queued }
struct ExecState { var orders: [ExecOrder]; var finished = false; var forOnboarding: Bool }
struct ExecToken: Identifiable { var id = UUID() }
struct ObAnswers: Codable { var term = 36; var amount = 1_000_000; var dd = 5.0; var excl: [String] = []; var cpn = "reinvest" }
public struct ObState: Codable { var step = 0; var msgs: [ChatMsg] = []; var ans = ObAnswers(); var sel: [String] = []; var typing = false; public var done = false; var filled = Set<Int>() }
enum LLMState: Equatable { case unknown, online, offline(String), disabled }
struct Payment: Identifiable { var id = UUID(); let bond: Bond; let date: Date; let amount: Double; let label: String }
/// Купон по бумаге счёта агента в графике выплат: для экранов хозяина (аналитика, календарь).
public struct AgentPayout: Identifiable {
    public let id = UUID()
    public let date: Date
    /// Купон до налога, ₽.
    public let amount: Double
    public let bondId: String
    public let bondName: String
}

/// Дата по-русски по часам устройства: «13 ноября», «13 ноября, 14:53».
func ruDate(_ d: Date, _ format: String) -> String {
    let f = DateFormatter()
    f.locale = Locale(identifier: "ru_RU")
    f.dateFormat = format
    return f.string(from: d)
}

@MainActor
public final class AppStore: ObservableObject {
    /// Приложение-хозяин: навигация, деньги, лента операций, сообщения. См. Product/Host/AgentHost.swift.
    public var host: AgentHost = NoHost()

    @Published public var market = Market()
    /// Текст, который нужно подставить в поле чата агента при открытии.
    @Published public var chatDraft = ""
    /// Клиент идёт в чат задать свой вопрос: поле ввода сразу получает фокус.
    @Published var chatFocusRequest = false
    /// Инвестиционные цели клиента: хранятся в снимке состояния и на сервере.
    @Published var goals: [InvestGoal] = []
    /// Доходность портфеля по счетам: по ней цели считают прогноз. Живёт до закрытия приложения.
    @Published var portfolioYields: [String: BPortfolioYield] = [:]
    /// Счета, по которым запрос доходности уже завершился, удачно или нет: до этого прогноз цели не показываем.
    @Published var portfolioYieldChecked: Set<String> = []
    /// Для какого состояния счёта доходность уже запрошена или запрашивается: повторно не спрашиваем, пока счёт не изменился.
    var portfolioYieldAsked: [String: AnyHashable] = [:]
    /// Текущий набор быстрых ответов в чате агента.
    @Published var chatMenu = "root"
    @Published var onboarding = false
    @Published var obPath: [ObRoute] = []
    @Published public var ob = ObState()
    @Published var quiz = QuizState()
    @Published var profileSaving = false
    @Published var profileSaveError: String?
    @Published var profileRetake = false
    @Published var obStart: ObStart = .quiz
    @Published var transcript: [ChatMsg] = []
    @Published public var decl: Decl? = nil
    @Published public var draft = Decl()
    @Published public var declV = 0
    @Published var busy = false
    @Published var plan: Plan? = nil
    @Published public var acc: Account? = nil
    @Published var accTab = "ov"
    @Published var props: [Proposal] = []
    @Published var journal: [JEntry] = []
    @Published var chat: [ChatMsg] = []
    @Published var beAttachmentUploads: Set<UUID> = []
    @Published public var audit: [AuditRec] = []
    @Published var exec: ExecState? = nil
    @Published var execCover: ExecToken? = nil
    @Published public var llm = LLMConfig.load()
    @Published var llmState: LLMState = .unknown
    @Published public var llmPing = ""
    @Published public var be = BackendConfig.load()
    @Published var beState: BackendState = .unknown
    @Published public var beAccounts: [BAccount] = []
    @Published public var beSelected: String? = nil
    @Published var bePortfolio: BPortfolio? = nil
    @Published var homeAccountReadPending = false
    var portfolioSnapshotMode: String?
    @Published var bePortfolioError: String? = nil
    /// Обзор активного демо-счёта за месяц: карточка на главной «Портфеля».
    @Published var beOverview: BOverview? = nil
    /// Сервер без /v1/accounts/{id}/overview (404): карточка остаётся в прежнем виде.
    @Published var beOverviewUnsupported = false
    /// Обзор не загрузился (сеть, T-Invest): карточка показывает простой список вместо вечной загрузки.
    @Published var beOverviewFailed = false
    /// Портфель, собранный сервером после настройки: корзина заявок на шаге «Ваш портфель».
    @Published var obBasketID: String? = nil
    /// Почему портфель не собрался (нет денег, нет торгов, нет связи).
    @Published var obBuildNote: String? = nil
    /// Выбор в конструкторе на экране сборки: срок и целевая доходность для этой покупки.
    @Published var obChoice = PortfolioConstructor.Choice()
    /// Диапазон бегунка доходности с сервера и признак, что он сейчас считается.
    @Published var obRange: BConstructorRange? = nil
    @Published var obRangeLoading = false
    var obRangeTask: Task<Void, Never>? = nil
    @Published var obRangeRevision = 0
    /// Для какого профиля, срока и суммы получен `obRange` и когда: тот же запрос в течение нескольких минут
    /// не повторяем, и экран сборки открывается с готовым числом, без серого бегунка.
    var obRangeKey: PortfolioConstructor.RangeKey? = nil
    var obRangeAt: Date? = nil
    /// Запрос, который сейчас идёт: такой же второй раз не отправляем.
    var obRangePending: PortfolioConstructor.RangeKey? = nil
    /// Биржа закрыта: портфель собран, но заявки можно отправить только в торговые часы.
    @Published var obMarketClosed = false
    /// Лента агента: что он заметил в портфеле и что предлагает.
    @Published var beFeed: [BAgentEvent] = []
    @Published var beFeedLoaded = false
    /// Когда сервер последний раз сверял счёт: строка под главным ответом «Мониторинга».
    @Published var beFeedCheckedAt: String? = nil
    /// Почему ленту не удалось прочитать ни разу: экран показывает причину и кнопку повтора вместо вечной загрузки.
    @Published var beFeedError: String? = nil
    /// Архив новостей эмитентов для «Мониторинга»; nil — ещё не прочитан или сервер его не отдаёт.
    @Published var beNewsArchive: BNewsArchive? = nil
    /// Событие, по которому идёт подтверждение или отказ.
    @Published var beFeedBusy: String? = nil
    /// Вкладка, которую нужно открыть на экране портфеля (например, «Мониторинг» из уведомления).
    @Published var portfolioTab: String? = nil
    /// Когда клиент последний раз отправил заявки портфеля: предложения вложить те же деньги после этого неверны.
    var basketSentAt: Date? = nil
    @Published var beOrder: BOrder? = nil
    /// Кнопка «Активные заявки» открывает экран заявок сразу на этой вкладке, а не на «Операциях».
    var ordersStartActive = false
    var backendSession: URLSession = .shared
    @Published var beBusy = false
    @Published var beStreamText = ""
    @Published var beStreamStatus = "Анализирую запрос"
    @Published var beStreamStartedAt: Date? = nil
    @Published var beAccountsError: String? = nil
    @Published var beLoaded = false
    @Published var beOrderBusy = false
    @Published var beContext: [BContextMsg] = []
    /// Корзины облигаций по request_id: карточка в чате берёт отсюда актуальный статус.
    @Published var beBaskets: [String: BBasket] = [:]
    /// Корзина, по которой идёт запрос подтверждения или отмены.
    @Published var beBasketBusy: String? = nil
    @Published var beSuggestion = ""
    @Published var beQueue: [String] = []
    @Published var beModel: BModelInfo? = nil
    @Published var beTradingMode: BTradingMode? = nil
    @Published var bePreferencesBusy = false
    @Published var beModelPreferencesLoading = false
    @Published var beModelPreferencesError: String? = nil
    var modelPreferenceGeneration = UUID()
    @Published var bePreferencesLoading = false
    @Published var bePreferencesError: String? = nil
    var tradingGeneration = UUID()
    var accountRefreshTask: Task<Void, Error>?
    var accountRefreshID = UUID()
    let overviewCache = ScreenReadCache<ScreenReadKey, BOverview>(lifetime: 20, capacity: 6)
    let bondCardCache = ScreenReadCache<ScreenReadKey, BBondCard>(lifetime: 30, capacity: 24)
    /// Налоги: готовый ответ живёт полминуты; неполный (купоны ещё не пришли) не запоминаем.
    let taxesCache = ScreenReadCache<ScreenReadKey, BTaxSummary>(lifetime: 30, capacity: 4, cacheable: { $0.isComplete })
    /// Последний полный ответ: вкладка показывает его сразу, пока в фоне приходит свежий.
    var lastTaxes: (scope: ScreenReadScope, value: BTaxSummary)?
    let bondChartCache = ScreenReadCache<ScreenReadKey, BBondChart>(lifetime: 60, capacity: 48, cacheable: { !$0.points.isEmpty })
    let catalogCache = ScreenReadCache<ScreenReadKey, BBondCatalog>(lifetime: 300, capacity: 1, cacheable: { !$0.bonds.isEmpty || !$0.picks.isEmpty })
    @Published var catalog: BBondCatalog?
    @Published var catalogFailed = false
    var catalogScope: ScreenReadScope?
    @Published var overviewGeneration = UUID()
    var accountNoticesTask: Task<Void, Never>?
    var accountNoticesUpdatedAt: Date?
    var tradingModeUncertain = false
    @Published var beMaxPayIn = 30_000_000
    @Published var beEstimate: JSONValue? = nil
    @Published var beEstimateFor: String? = nil
    @Published var beEstimateError: String? = nil
    @Published var beEstimateNeedsRebuild = false
    /// Агент на паузе: новые события не разбираются, решений и уведомлений нет.
    @Published public var paused = false
    /// Уведомления от агента. Хранятся между запусками.
    @Published public var notificationsOn: Bool = UserDefaults.standard.object(forKey: "agent.notifications") as? Bool ?? true {
        didSet { UserDefaults.standard.set(notificationsOn, forKey: "agent.notifications") }
    }
    /// Время приветствия в чате агента: ставится один раз и при повторных открытиях чата не меняется.
    var greetTime = ChatMsg.clock()

    @Published public var accountUser: BUser? = nil
    @Published public var restoringSession = true
    @Published public var pinLocked = true
    @Published public var pinNeedsSetup = false
    @Published public var pinError: String?
    @Published public var pinRetryAt: Date?
    @Published public var biometricKind: DeviceBiometry = .none
    @Published public var biometricInProgress = false
    var biometricAuthenticator: BiometricAuthenticating = DeviceBiometrics()
    /// Где хранится выбор «входить по Face ID»; тесты подставляют своё хранилище.
    var loginDefaults: UserDefaults = .standard
    var biometricAttempted = false
    var pinLockGeneration = UUID()
    var sessionSyncTask: Task<Void, Never>?
    var stateMutationVersion = 0
    @Published public var syncError: String? = nil
    var authenticatedServer: String?
    var chatGeneration = UUID()
    var sessionGeneration = UUID()
    var stateRevision = 0
    var restoringState = false
    var stateSyncInFlight = false
    var needsStateSync = false
    var stateConflict = false
    var seenReminderIDs = Set<String>()
    var persistenceTask: Task<Void, Never>?
    var persistenceSubscriptions = Set<AnyCancellable>()
    public init() { installPersistenceObservers() }

    var pid = 140
    private var cache: [String: (Plan, Metrics)] = [:]

    public var pending: [Proposal] { props.filter { $0.status == .new } }

    // MARK: служебное
    func hhmm() -> String { ruDate(Date(), "HH:mm") }
    func tick() -> String { hhmm() }
    private func nextId() -> String { pid += 1; return String(format: "%04d", pid) }

    public func quote(_ amount: Int, _ months: Int) -> (Plan, Metrics) {
        let key = "\(amount)|\(months)|\(market.ver)"
        if let c = cache[key] { return c }
        var d = Decl(); d.amount_rub = amount; d.horizon_months = months
        let p = build(d, market)
        let r = (p, metr(p.hold, p.cash, d, market))
        cache[key] = r
        return r
    }
    public func metrics() -> Metrics? {
        guard let a = acc, let d = decl else { return nil }
        return metr(a.hold, a.cash, d, market)
    }

    func declDict(_ d: Decl) -> Any {
        guard let data = try? JSONEncoder().encode(d) else { return [:] }
        return (try? JSONSerialization.jsonObject(with: data)) ?? [:]
    }
    public func declJSON(_ d: Decl) -> String {
        let e = JSONEncoder(); e.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
        return (try? e.encode(d)).flatMap { String(data: $0, encoding: .utf8) } ?? ""
    }
    func logAudit(_ action: String, _ payload: [String: Any]) {
        var p = payload
        let ts = ruDate(Date(), "yyyy-MM-dd HH:mm:ss")
        p["ts"] = ts; p["action"] = action
        p["rules_version"] = "rules-1.0 / профиль v\(declV)"
        p["engine"] = "core-0.3"; p["model"] = "шаблоны (MVP: T-Pro 2.0)"
        let data = (try? JSONSerialization.data(withJSONObject: p, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])) ?? Data()
        audit.append(AuditRec(ts: ts, action: action, json: String(data: data, encoding: .utf8) ?? ""))
    }
    func journalAdd(_ tag: String, _ text: String, _ pid: String? = nil) {
        journal.insert(JEntry(ts: ruDate(Date(), "d MMMM, HH:mm"), tag: tag, text: text, pid: pid), at: 0)
    }
    // MARK: диалог настройки
    static let chipLabels: [[String]] = [
        ["1 год", "2 года", "3 года", "5 лет"],
        ["300 000 ₽", "1 000 000 ₽", "3 000 000 ₽"],
        ["Спокойно подожду", "Понервничаю, но подожду", "Захочу всё продать"],
        ["Девелопмент", "Банки", "Лизинг", "Нефтегаз", "МФО"],
        ["Реинвестировать", "Выплачивать на карту"],
    ]
    static let exclKeys = ["девелопмент", "банки", "лизинг", "нефтегаз", "МФО"]

    func question(_ step: Int) -> String {
        let a = ob.ans
        switch step {
        case 0: return "На какой срок откладываете деньги?"
        case 1: return "\(capFirst(yearsTxt(a.term))), деньги вернутся \(byDat(a.term)). Какую сумму вкладываете?"
        case 2: return "Через месяц портфель временно стоит на \(rub(Double(a.amount) * 0.04)) меньше. К сроку цена вернётся. Что сделаете?"
        case 3: return "В какие отрасли не вкладывать?"
        default: return "Что делать с купонами?"
        }
    }
    private func agentSay(_ text: String, then: (() -> Void)? = nil) {
        ob.typing = true
        Task {
            try? await Task.sleep(nanoseconds: 650_000_000)
            self.ob.typing = false
            self.ob.msgs.append(ChatMsg(me: false, text: text))
            then?()
        }
    }
    /// Анкета инвестиционного профиля.
    public func startOnboarding() {
        guard !profileSaving else { return }
        profileRetake = decl != nil; profileSaveError = nil
        quiz = QuizState(previous: decl); obPath = []; obStart = .quiz; obChoice = .init(); onboarding = true
    }
    /// Сбор портфеля по готовому профилю.
    func startPortfolioSetup() {
        obPath = []; obStart = .fund; obBasketID = nil; obBuildNote = nil; obChoice = .init(); onboarding = true
    }
    func quizNext() {
        guard quiz.canGoOn else { return }
        if quiz.step < QuizStep.allCases.count - 1 { quiz.step += 1 } else { obPath.append(.result) }
    }
    func quizBack() { if quiz.step > 0 { quiz.step -= 1 } }
    /// Клиент подтвердил профиль на экране результата.
    func profileConfirm() async {
        guard !profileSaving else { return }
        let owner = sessionGeneration
        profileSaving = true; profileSaveError = nil
        defer { if owner == sessionGeneration { profileSaving = false } }
        var d = declFromQuiz(quiz, base: decl)
        d.confirmed = true
        if usesServerAccount {
            guard beOnline else { profileSaveError = "Нет соединения с сервером. Подключитесь и сохраните профиль ещё раз."; return }
            do {
                guard let dict = declDict(d) as? [String: Any] else { return }
                try await call { try await $0.putDeclaration(dict) }
                guard let value = try await call({ try await $0.confirmDeclaration() }),
                      let saved = Self.declFromServer(value), saved.confirmed == true,
                      saved.profile_type == d.profile_type else {
                    profileSaveError = "Сервер не подтвердил новый профиль. Попробуйте сохранить ещё раз."
                    return
                }
                d = saved
            } catch {
                guard owner == sessionGeneration else { return }
                profileSaveError = "Не удалось сохранить профиль: \(error.localizedDescription)"
                return
            }
        }
        guard owner == sessionGeneration else { return }
        decl = d; draft = d; declV += 1
        logAudit("save_profile", ["version": declV, "profile": declDict(d)])
        if profileRetake || hasPortfolio {
            onboarding = false; obPath = []
            host.show([.profile])
            showToast("Инвестиционный профиль обновлён")
            Task { await beLoadFeed() }
        } else {
            // The profile is saved. Leaving the builder should return to the
            // product instead of reopening a completed questionnaire.
            startPortfolioSetup()
        }
    }
    /// Правки ограничений в «Моём профиле» сохраняются сразу.
    func profileSaveEdits() {
        guard decl != nil, draft != decl else { return }
        draft.confirmed = true
        decl = draft; declV += 1
        logAudit("save_profile", ["version": declV, "profile": declDict(draft)])
        beSyncDeclaration()
    }
    func obChip(_ i: Int) {
        guard !ob.typing, !ob.done else { return }
        let step = ob.step
        switch step {
        case 0: ob.ans.term = [12, 24, 36, 60][i]
        case 1: ob.ans.amount = [300_000, 1_000_000, 3_000_000][i]
        case 2: ob.ans.dd = [10.0, 5, 3][i]
        case 4: ob.ans.cpn = i == 0 ? "reinvest" : "payout"
        default: break
        }
        advance(Self.chipLabels[step][i])
    }
    func obToggle(_ k: String) {
        if let i = ob.sel.firstIndex(of: k) { ob.sel.remove(at: i) } else { ob.sel.append(k) }
    }
    func obNone() { ob.ans.excl = []; advance("Ничего не исключать") }
    func obMultiDone() {
        ob.ans.excl = ob.sel
        let labels = Self.exclKeys.enumerated().filter { ob.sel.contains($0.element) }.map { Self.chipLabels[3][$0.offset] }
        advance(labels.joined(separator: ", "))
    }

    /// Свободный текст: сначала T-Pro 2.0, при ошибке — локальный разбор текущего вопроса.
    func obSend(_ raw: String) {
        let t = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty, !ob.typing, !ob.done else { return }
        ob.msgs.append(ChatMsg(me: true, text: t))
        guard llm.enabled else { llmState = .disabled; localParse(t); return }
        ob.typing = true
        let cfg = llm, known = knownSlots(), q = question(ob.step)
        Task {
            do {
                let res = try await LLMClient(config: cfg).extract(known: known, question: q, userText: t)
                self.llmState = .online
                let before = self.ob.filled
                let reply = self.applySlots(res.slots, userText: t)
                let added = self.ob.filled.subtracting(before)
                self.logAudit("llm_extract_slots", ["model": cfg.model, "endpoint": cfg.baseURL, "latency_ms": res.latencyMs,
                                                    "json_schema": res.usedSchema, "user_text": t, "raw_output": res.raw,
                                                    "accepted_fields": added.sorted().map { Self.slotNames[$0] }])
                self.ob.typing = false
                if added.isEmpty {
                    self.agentSay(reply ?? "Не совсем понял. Выберите вариант или напишите иначе.")
                } else {
                    self.proceed(prefix: reply)
                }
            } catch {
                self.llmState = .offline(error.localizedDescription)
                self.logAudit("llm_error", ["model": cfg.model, "endpoint": cfg.baseURL, "error": error.localizedDescription])
                self.ob.typing = false
                self.localParse(t)
            }
        }
    }
    private func localParse(_ t: String) {
        if parseAnswer(t) { ob.filled.insert(ob.step); proceed(prefix: nil) }
        else { agentSay("Не понял. Выберите вариант или напишите иначе.") }
    }
    private func parseAnswer(_ t: String) -> Bool {
        let l = t.lowercased()
        switch ob.step {
        case 0:
            var n: Int? = nil
            if let g = rxMatch(l, "(\\d+)\\s*(мес|год|лет|г)") {
                let v = Int(g[1]) ?? 0
                n = g[2].hasPrefix("мес") ? v : v * 12
            } else {
                let words = ["один": 1, "одного": 1, "два": 2, "двух": 2, "три": 3, "трёх": 3, "трех": 3, "четыре": 4, "пять": 5, "пяти": 5]
                if rxHas(l, "год|лет") { for (w, v) in words where l.contains(w) { n = v * 12 } }
                if n == nil && rxHas(l, "полгода|год") { n = 12 }
            }
            guard let nn = n else { return false }
            ob.ans.term = min(60, max(12, Int((Double(nn) / 12).rounded()) * 12))
            return true
        case 1:
            var s = l.replacingOccurrences(of: ",", with: ".")
            s = s.replacingOccurrences(of: "(\\d)\\s+(?=\\d)", with: "$1", options: .regularExpression)
            guard let g = rxMatch(s, "(\\d+(?:\\.\\d+)?)\\s*(млн|миллион|тыс|т\\b|к\\b)?"), var v = Double(g[1]) else { return false }
            if g[2].hasPrefix("м") { v *= 1e6 } else if !g[2].isEmpty { v *= 1e3 }
            ob.ans.amount = Int(min(5e7, max(50_000, (v / 1000).rounded() * 1000)))
            return true
        case 2:
            if rxHas(l, "нерв|переж|волн") { ob.ans.dd = 5 }
            else if rxHas(l, "прод|выв|заб|выйд") { ob.ans.dd = 3 }
            else if rxHas(l, "спок|подожд|жд|ничего") { ob.ans.dd = 10 }
            else { return false }
            return true
        case 3:
            if rxHas(l, "ничего|нет|любые") { ob.ans.excl = []; return true }
            var r: [String] = []
            if rxHas(l, "девел|строит|застрой") { r.append("девелопмент") }
            if rxHas(l, "банк") { r.append("банки") }
            if rxHas(l, "лизинг") { r.append("лизинг") }
            if rxHas(l, "нефт|газ") { r.append("нефтегаз") }
            if rxHas(l, "мфо|микро") { r.append("МФО") }
            if r.isEmpty { return false }
            ob.ans.excl = r
            return true
        default:
            if rxHas(l, "карт|выпл|получ") { ob.ans.cpn = "payout"; return true }
            if rxHas(l, "реинв|покуп|докуп") { ob.ans.cpn = "reinvest"; return true }
            return false
        }
    }
    static let slotNames = ["horizon_months", "amount_rub", "max_drawdown_pct", "excluded_sectors", "coupon_policy"]
    private func knownSlots() -> String {
        let a = ob.ans
        var parts: [String] = []
        if ob.filled.contains(0) { parts.append("срок \(a.term) мес.") }
        if ob.filled.contains(1) { parts.append("сумма \(a.amount) ₽") }
        if ob.filled.contains(2) { parts.append("реакция на просадку: \(a.dd == 10 ? "calm" : a.dd == 5 ? "nervous" : "sell")") }
        if ob.filled.contains(3) { parts.append("исключить: \(a.excl.isEmpty ? "ничего" : a.excl.joined(separator: ", "))") }
        if ob.filled.contains(4) { parts.append("купоны: \(a.cpn)") }
        return parts.joined(separator: "; ")
    }
    /// Принимает поля от модели только после проверки кодом. Возвращает реплику модели, если в ней нет чисел, которых не было у клиента.
    private func applySlots(_ x: SlotExtraction, userText: String) -> String? {
        if let m = x.horizon_months, m >= 6, m <= 120 {
            ob.ans.term = min(60, max(12, Int((Double(m) / 12).rounded()) * 12)); ob.filled.insert(0)
        }
        if let v = x.amount_rub, v >= 10_000, v <= 1_000_000_000 {
            ob.ans.amount = Int(min(5e7, max(50_000, (Double(v) / 1000).rounded() * 1000))); ob.filled.insert(1)
        }
        if let r = x.risk_reaction, let dd = ["calm": 10.0, "nervous": 5, "sell": 3][r] { ob.ans.dd = dd; ob.filled.insert(2) }
        if let e = x.excluded_sectors {
            ob.ans.excl = e.filter { SECTOR_KEYS.contains($0) }.reduce(into: [String]()) { if !$0.contains($1) { $0.append($1) } }
            ob.filled.insert(3)
        }
        if let c = x.coupon_policy, c == "reinvest" || c == "payout" { ob.ans.cpn = c; ob.filled.insert(4) }
        guard let r = x.reply?.trimmingCharacters(in: .whitespacesAndNewlines), !r.isEmpty, r.count <= 220 else { return nil }
        let a = ob.ans
        let ok = verify(r, [userText, "\(a.term)", yearsTxt(a.term), "\(a.term / 12)", "\(a.amount)", rub(Double(a.amount))])
        return ok.ok == ok.n ? r : nil
    }
    private func advance(_ label: String) {
        ob.msgs.append(ChatMsg(me: true, text: label))
        ob.filled.insert(ob.step)
        proceed(prefix: nil)
    }
    private func proceed(prefix: String?) {
        ob.sel = []
        if let next = (0..<5).first(where: { !ob.filled.contains($0) }) {
            ob.step = next
            agentSay([prefix, question(next)].compactMap { $0 }.joined(separator: "\n\n"))
            return
        }
        ob.step = 5
        let a = ob.ans
        var d = Decl()
        d.horizon_months = a.term; d.amount_rub = a.amount; d.max_drawdown_pct = a.dd
        d.min_rating = a.dd == 3 ? "AA-" : "A-"; d.excluded_sectors = a.excl; d.coupon_policy = a.cpn
        draft = d
        logAudit("save_declaration_draft", ["dialog": ob.msgs.filter { $0.me }.map { $0.text }, "declaration": declDict(d)])
        agentSay([prefix, "Готово, профиль собран. Проверьте его на следующем экране."].compactMap { $0 }.joined(separator: " ")) { self.ob.done = true }
    }

    // MARK: модель
    public func saveLLM() { llm.save(); llmState = llm.enabled ? .unknown : .disabled }
    public func pingLLM() {
        llm.save()
        llmPing = "Проверяем…"
        let cfg = llm
        Task {
            do {
                let models = try await LLMClient(config: cfg).ping()
                self.llmState = .online
                self.llmPing = models.isEmpty ? "Сервер отвечает" : "В сети: " + models.prefix(3).joined(separator: ", ")
            } catch {
                self.llmState = .offline(error.localizedDescription)
                self.llmPing = "Нет связи: " + error.localizedDescription
            }
        }
    }
    func closeOnboarding(toCatalog: Bool) {
        onboarding = false
        if toCatalog { host.openCatalog() }
    }

    // MARK: правила, пополнение, покупка
    func toRules() { transcript = ob.msgs; obPath.append(.rules) }
    func rulesOk() {
        guard !busy else { return }
        decl = draft
        if declV == 0 { declV = 1 }
        logAudit("save_declaration", ["version": declV, "declaration": declDict(draft)])
        if beOnline, let i = obPath.firstIndex(of: .proposal) {
            // Правила изменили с экрана портфеля: возвращаемся на шаг раньше и собираем заново по новым правилам.
            obPath = Array(obPath.prefix(i))
            markPendingBasketsStale()
            beBuildSetupPortfolio(waitForRules: true)
            return
        }
        beSyncDeclaration()
        if let i = obPath.firstIndex(of: .proposal) {
            plan = build(draft, market)
            obPath = Array(obPath.prefix(i + 1))
        } else { obPath.append(.fund) }
    }
    func openRulesFromProposal() { if let d = decl { draft = d }; obPath.append(.rules) }
    /// «Мой профиль».
    public func openRulesEdit() {
        if let d = decl { draft = d }
        host.show([.profile])
    }
    func rulesSave() {
        if draft != decl {
            decl = draft; declV += 1
            journalAdd("Профиль", "Профиль изменён, версия \(declV). Портфель проверен.")
            logAudit("save_declaration", ["version": declV, "declaration": declDict(draft)])
            beSyncDeclaration()
        }
        host.close()
    }
    /// Сбор портфеля на выбранную сумму.
    func fundGo(amount: Int) {
        guard var d = decl else { return }
        d.amount_rub = amount; decl = d; draft = d
        fundGo()
    }
    /// Шаг демо-сборки без экрана: назад с предложения — туда, откуда клиент начал сборку.
    func leaveDemoBuildStep() {
        if obPath.last == .fund { obPath.removeLast() } else { closeOnboarding(toCatalog: false) }
    }
    func fundGo() {
        guard let d = decl else { return }
        if beOnline { beBuildSetupPortfolio(waitForRules: false); return }
        busy = true
        Task {
            try? await Task.sleep(nanoseconds: 1_100_000_000)
            let p = build(d, self.market)
            self.plan = p
            let m = metr(p.hold, p.cash, d, self.market)
            self.logAudit("build_portfolio", ["declaration": self.declDict(d), "issues": p.hold.count, "gross_ytm": (m.gross * 100).rounded() / 100,
                                              "net_yield": (m.net * 100).rounded() / 100, "duration": (m.dur * 100).rounded() / 100, "avg_rating": m.avg,
                                              "warnings": p.warn.map { $0.text }])
            self.busy = false
            self.obPath.append(.proposal)
        }
    }
    func planFix(_ n: Int) {
        guard var d = decl else { return }
        d.min_issues = n; decl = d; draft = d; declV += 1
        plan = build(d, market)
    }
    func buyPlan() {
        guard let d = decl, let p = plan else { return }
        let m = metr(p.hold, p.cash, d, market)
        logAudit("create_proposal → orders", ["orders": p.hold.map { ["instrument": B($0.id).name, "side": "buy", "qty": $0.qty] as [String: Any] },
                                             "net_yield": (m.net * 100).rounded() / 100, "checks": "passed"])
        let orders = p.hold.map { Order(side: .buy, bid: $0.id, qty: $0.qty, price: market.px(B($0.id))) }
        runExec(orders, partial: false, onboarding: true) {
            self.chat.append(contentsOf: self.transcript)
            _ = self.finishBuy()
        }
        obPath.append(.exec)
    }
    @discardableResult
    private func finishBuy() -> Metrics {
        let d = decl!, p = plan!
        let m = metr(p.hold, p.cash, d, market)
        acc = Account(hold: p.hold, cash: p.cash, dep: Double(d.amount_rub))
        host.record(AgentOperation(kind: .topup, title: "Пополнение счёта", amount: Double(d.amount_rub)))
        recordOrders(p.hold.map { Order(side: .buy, bid: $0.id, qty: $0.qty, price: market.px(B($0.id))) })
        journalAdd("Портфель", "Портфель собран: \(p.hold.count) облигаций, доходность \(pct(m.net)) после налога \(byDat(d.horizon_months)).")
        chat.append(ChatMsg(me: false, text: "Портфель собран: \(p.hold.count) облигаций на \(rub(m.inv)), доходность \(pct(m.net)) после налога. Напишу, когда понадобится ваше решение."))
        return m
    }
    private func runExec(_ orders: [Order], partial: Bool, onboarding: Bool, done: @escaping () -> Void) {
        exec = ExecState(orders: orders.map { ExecOrder(order: $0) }, forOnboarding: onboarding)
        var steps: [(Int, ExecSt)] = []
        for (i, o) in orders.enumerated() {
            if partial && o.side == .buy { steps.append((i, .partial)) }
            steps.append((i, .filled))
        }
        Task {
            for (i, st) in steps {
                try? await Task.sleep(nanoseconds: 320_000_000)
                withAnimation(.easeOut(duration: 0.2)) { self.exec?.orders[i].st = st }
            }
            done()
            withAnimation { self.exec?.finished = true }
            UINotificationFeedbackGenerator().notificationOccurred(.success)
        }
    }
    func execFinish() {
        if exec?.forOnboarding == true {
            onboarding = false; obPath = []
            host.show([.account])
        } else { execCover = nil }
    }
    public func quickStart() {
        reset()
        let d = Decl()
        decl = d; draft = d; declV = 1
        plan = build(d, market)
        let m = finishBuy()
        logAudit("quick_start", ["declaration": declDict(d), "issues": plan?.hold.count ?? 0, "net_yield": (m.net * 100).rounded() / 100])
        openAccount()
    }
    public func reset() {
        market = Market(); cache = [:]
        onboarding = false; obPath = []; ob = ObState(); transcript = []
        decl = nil; draft = Decl(); declV = 0; busy = false; plan = nil
        acc = nil; accTab = "ov"; props = []; journal = []; chat = []; audit = []; chatMenu = "root"
        exec = nil; execCover = nil; paused = false; goals = []; greetTime = ChatMsg.clock()
        pid = 140
    }

    // MARK: события
    /// Пауза: событие не разбираем, клиенту — подсказка, как включить агента.
    private func pausedSkip() -> Bool {
        if paused { showToast("Агент на паузе. Включите его на счёте T-Bonds") }
        return paused
    }
    public func pauseAgent() {
        guard !paused else { return }
        paused = true
        journalAdd("Агент", "Агент на паузе. Бумаги остаются на счёте, новых решений и уведомлений не будет.")
        logAudit("agent_paused", [:])
    }
    public func resumeAgent() {
        guard paused else { return }
        paused = false
        journalAdd("Агент", "Агент снова следит за портфелем.")
        logAudit("agent_resumed", [:])
    }

    public func evDown() {
        guard let a = acc, let d = decl else { showToast("Сначала соберите портфель"); return }
        guard !pausedSkip() else { return }
        let corp = a.hold.map { ($0, B($0.id)) }
            .filter { !$0.1.gov && rIdx(market.rat($0.1)) <= rIdx(d.min_rating) }
            .sorted { let r0 = rIdx(market.rat($0.1)), r1 = rIdx(market.rat($1.1)); return r0 != r1 ? r0 > r1 : $0.1.dur > $1.1.dur }
        guard let first = corp.first else { showToast("Нет корпоративных бумаг"); return }
        let b = first.1
        let old = market.rat(b)
        let neu = rIdx(old) >= rIdx("BBB+") ? RATING[min(rIdx(old) + 1, RATING.count - 1)] : "BBB+"
        let newPx = (market.px(b) * (1 - CFG.drop) * 100).rounded() / 100
        let newY = ((market.ytm(b) + CFG.drop * 100 / max(b.dur, 0.5)) * 10).rounded() / 10
        market.r[b.id] = neu; market.p[b.id] = newPx; market.y[b.id] = newY; market.ver += 1
        let cands = findRepl(a.hold, d, market, b.id)
        guard !cands.isEmpty else { showToast("Нет замен под ваш профиль"); return }
        let id = nextId()
        var p = Proposal(id: id, kind: .down, ts: tick())
        p.target = b.id; p.old = old; p.neu = neu; p.cands = cands.map { $0.id }; p.sel = cands[0].id
        let k = evalSwitch(a.hold, a.cash, d, market, b.id, p.sel)
        p.calc = k
        props.append(p)
        logAudit("evaluate_switch", ["event": ["type": "rating_downgrade", "issuer": b.issuer, "from": old, "to": neu, "agency": "АКРА"],
                                     "candidates": cands.map { $0.name }, "sell": ["instrument": b.name, "qty": k.sellQty] as [String: Any],
                                     "buy": ["instrument": B(p.sel).name, "qty": k.q] as [String: Any], "exit_cost_rub": Int(k.exit.rounded()),
                                     "net_before": (k.before.net * 100).rounded() / 100, "net_after": (k.after.net * 100).rounded() / 100,
                                     "checks": k.chk.allSatisfy { $0.ok } ? "passed" : "failed"])
        journalAdd("Решение", "Рейтинг \(b.issuer) снижен до \(neu), это ниже условия профиля «рейтинг от \(d.min_rating)». Подготовил замену.", id)
        chat.append(ChatMsg(me: false, text: "Рейтинг \(b.issuer) снижен до \(neu)", pid: id))
        showPush("Рейтинг \(b.issuer) снижен до \(neu). Подготовил замену, нужно ваше решение.", pid: id)
    }
    public func evCoupon() {
        guard var a = acc, let d = decl else { showToast("Сначала соберите портфель"); return }
        guard !pausedSkip() else { return }
        let h = a.hold.max { Double($0.qty) * B($0.id).coupon / Double(B($0.id).freq) < Double($1.qty) * B($1.id).coupon / Double(B($1.id).freq) }!
        let b = B(h.id)
        let gross = Double(h.qty) * b.coupon * 10 / Double(b.freq), net = gross * (1 - CFG.ndfl)
        host.record(AgentOperation(kind: .coupon, title: "Купон \(b.name)", amount: gross, bond: b.id))
        host.record(AgentOperation(kind: .tax, title: "Налог на купон", amount: -(gross - net)))
        if d.coupon_policy == "payout" {
            journalAdd("Выплата", "Купон \(b.name): \(rub(net)) после налога переведены на карту.")
            showPush("Купон \(b.name): \(rub(net)) на карту.")
            return
        }
        a.cash += net; acc = a
        journalAdd("Выплата", "Купон \(b.name): \(rub(net)) после налога. На счёте \(rub(a.cash)).")
        let m = metr(a.hold, a.cash, d, market)
        let cands = a.hold.map { B($0.id) }.filter { x in
            eligible(d, x, market) && (x.gov || Double(a.hold.first { $0.id == x.id }!.qty) * market.cost(x) / m.val * 100 < d.max_issuer_share_pct - 1)
        }.sorted { market.ytm($0) > market.ytm($1) }
        guard let t = cands.first else { showPush("Купон \(rub(net)). Копим на следующую покупку."); return }
        let q = Int(floor(a.cash / (market.cost(t) * (1 + CFG.comm))))
        guard q >= 1 else { showPush("Купон \(rub(net)). Копим на следующую покупку."); return }
        let spent = Double(q) * market.cost(t) * (1 + CFG.comm)
        let nh = a.hold.map { x -> Holding in
            x.id == t.id ? Holding(id: x.id, qty: x.qty + q, buy: (x.buy * Double(x.qty) + market.cost(t) * Double(q)) / Double(x.qty + q)) : x
        }
        let after = metr(nh, a.cash - spent, d, market)
        let orders = [Order(side: .buy, bid: t.id, qty: q, price: market.px(t))]
        let id = nextId()
        var p = Proposal(id: id, kind: .reinv, ts: tick())
        p.reinv = ReinvCalc(bid: t.id, q: q, spent: spent, cashBefore: a.cash, cashAfter: a.cash - spent, before: m, after: after,
                            nh: nh, orders: orders, chk: checks(d, nh, after, market, orders))
        props.append(p)
        logAudit("reinvest", ["cash": Int(a.cash.rounded()), "buy": ["instrument": t.name, "qty": q] as [String: Any], "spent": Int(spent.rounded())])
        chat.append(ChatMsg(me: false, text: "Купоны: докупить \(q) шт. \(t.name)", pid: id))
        showPush("Купон \(rub(net)). Предлагаю докупить \(q) шт. \(t.name).", pid: id)
    }
    public func evCB() {
        guard let a = acc, let d = decl else { showToast("Сначала соберите портфель"); return }
        guard !pausedSkip() else { return }
        let before = metr(a.hold, a.cash, d, market).val
        market.key -= 1
        for b in UNIVERSE {
            market.p[b.id] = ((market.p[b.id] ?? b.price) * (1 + b.dur * 0.01) * 100).rounded() / 100
            market.y[b.id] = (((market.y[b.id] ?? b.ytm) - 1) * 10).rounded() / 10
        }
        market.ver += 1
        let dv = metr(a.hold, a.cash, d, market).val - before
        let key = num(market.key, 0)
        journalAdd("ЦБ", "Ключевая ставка снижена до \(key)%. Портфель подорожал на \(rub(dv)), купоны прежние.")
        chat.append(ChatMsg(me: false, text: "ЦБ снизил ставку до \(key)%. Вклады подешевеют, а купоны ваших облигаций прежние. Портфель подорожал на \(rub(dv))."))
        logAudit("event_assessment", ["event": ["type": "cbr_rate", "key_rate": market.key] as [String: Any], "decision": "no_action", "portfolio_value_change_rub": Int(dv.rounded())])
        showPush("ЦБ снизил ставку до \(key)%. Портфель подорожал на \(rub(dv)).")
    }

    // MARK: решения
    func proposal(_ id: String) -> Proposal? { props.first { $0.id == id } }
    func liveCalc(_ p: Proposal) -> SwitchCalc? {
        guard let a = acc, let d = decl else { return p.calc }
        return p.status == .new ? evalSwitch(a.hold, a.cash, d, market, p.target, p.sel) : p.calc
    }
    func explain(_ p: Proposal, _ k: SwitchCalc) -> (String, Verify) {
        let b = B(p.target), c = B(k.cid), mr = decl?.min_rating ?? "A-"
        let text = "\(ruDate(p.at, "d MMMM")) \(p.agency) понизило рейтинг компании \(b.issuer) с \(p.old) до \(p.neu). Это ниже условия вашего профиля «рейтинг от \(mr)». Предлагаю продать \(k.sellQty) шт. \(b.name) и купить \(k.q) шт. \(c.name) с рейтингом \(market.rat(c)) и погашением \(matTxt(c)). Выход сейчас стоит \(rub(-k.exit)), доходность портфеля после налога станет \(pct(k.after.net))."
        return (text, verify(text, [ruDate(p.at, "d"), "\(k.sellQty)", "\(k.q)", rub(-k.exit), pct(k.after.net), matTxt(c), b.name, c.name]))
    }
    /// Реинвестирование по текущему счёту: пока решение открыто, позиции и деньги могли измениться.
    func liveReinv(_ p: Proposal) -> ReinvCalc? {
        guard let r = p.reinv, p.status == .new, let a = acc, let d = decl else { return p.reinv }
        let t = B(r.bid), c = market.cost(t)
        let q = min(r.q, Int(floor(a.cash / (c * (1 + CFG.comm)))))
        guard q >= 1 else { return r }
        let spent = Double(q) * c * (1 + CFG.comm)
        let nh = a.hold.map { x -> Holding in
            x.id == t.id ? Holding(id: x.id, qty: x.qty + q, buy: (x.buy * Double(x.qty) + c * Double(q)) / Double(x.qty + q)) : x
        }
        let before = metr(a.hold, a.cash, d, market), after = metr(nh, a.cash - spent, d, market)
        let orders = [Order(side: .buy, bid: t.id, qty: q, price: market.px(t))]
        return ReinvCalc(bid: t.id, q: q, spent: spent, cashBefore: a.cash, cashAfter: a.cash - spent, before: before, after: after,
                         nh: nh, orders: orders, chk: checks(d, nh, after, market, orders))
    }
    /// Почему реинвестирование нельзя подтвердить: текст для клиента и решение, которое нужно принять раньше.
    func reinvBlock(_ r: ReinvCalc) -> (text: String, pid: String?)? {
        guard r.chk.contains(where: { !$0.ok }) else { return nil }
        let mr = decl?.min_rating ?? "A-"
        if let h = r.nh.first(where: { rIdx(market.rat(B($0.id))) > rIdx(mr) }) {
            let b = B(h.id)
            let open = pending.first { $0.kind == .down && $0.target == b.id }
            var t = "Подтвердить пока нельзя: \(b.name) с рейтингом \(market.rat(b)) не подходит профилю: «рейтинг от \(mr)»."
            if let o = open { t += " Сначала решите, что делать с этой бумагой, — решение № \(o.id)." }
            return (t, open?.id)
        }
        let failed = r.chk.filter { !$0.ok }.map { "«\($0.text)»" }.joined(separator: ", ")
        return ("Подтвердить пока нельзя: не пройдена проверка \(failed).", nil)
    }
    func selectAlt(_ pid: String, _ cid: String) {
        if let i = props.firstIndex(where: { $0.id == pid }) { props[i].sel = cid }
    }
    func confirmProposal(_ pid: String) {
        guard let i = props.firstIndex(where: { $0.id == pid }), let a = acc, let d = decl else { return }
        let p = props[i]
        if p.kind == .down {
            let k = evalSwitch(a.hold, a.cash, d, market, p.target, p.sel)
            props[i].calc = k
            logAudit("execute_orders (backend)", ["proposal": pid, "confirmed_by": "client", "exit_cost_rub": Int(k.exit.rounded()),
                                                  "orders": k.orders.map { ["instrument": B($0.bid).name, "side": $0.side == .sell ? "sell" : "buy", "qty": $0.qty] as [String: Any] }])
            runExec(k.orders, partial: true, onboarding: false) {
                self.acc?.hold = k.nh; self.acc?.cash += k.rest
                self.recordOrders(k.orders)
                if let j = self.props.firstIndex(where: { $0.id == pid }) { self.props[j].status = .done }
                self.journalAdd("Исполнено", "Продано \(k.sellQty) шт. \(B(p.target).name), куплено \(k.q) шт. \(B(k.cid).name). Цена выхода \(rub(k.exit)).", pid)
                self.chat.append(ChatMsg(me: false, text: "Замена исполнена. Портфель снова соответствует профилю, доходность \(pct(k.after.net))."))
            }
        } else if let r = liveReinv(p) {
            guard reinvBlock(r) == nil else { showToast("Сначала исправьте расхождение с профилем"); return }
            logAudit("execute_orders (backend)", ["proposal": pid, "confirmed_by": "client", "orders": [["instrument": B(r.bid).name, "side": "buy", "qty": r.q] as [String: Any]]])
            runExec(r.orders, partial: false, onboarding: false) {
                self.acc?.hold = r.nh; self.acc?.cash = r.cashAfter
                self.recordOrders(r.orders)
                if let j = self.props.firstIndex(where: { $0.id == pid }) { self.props[j].status = .done }
                self.journalAdd("Исполнено", "Докуплено \(r.q) шт. \(B(r.bid).name) на \(rub(r.spent)).", pid)
            }
        }
        execCover = ExecToken()
    }
    private func setStatus(_ pid: String, _ st: PropStatus) {
        if let i = props.firstIndex(where: { $0.id == pid }) { props[i].status = st }
    }
    func keepRemind(_ pid: String) {
        guard let p = proposal(pid) else { return }
        setStatus(pid, .rejected)
        journalAdd("Решение", "\(B(p.target).name) оставлена. Напомню через 30 дней.", pid)
        logAudit("proposal_rejected", ["proposal": pid, "reminder_days": 30])
        host.close()
    }
    func keepChange(_ pid: String) {
        guard let p = proposal(pid), var d = decl else { return }
        setStatus(pid, .rejected)
        d.min_rating = p.neu; decl = d; draft = d; declV += 1
        journalAdd("Профиль", "Профиль изменён: рейтинг от \(p.neu).", pid)
        logAudit("save_declaration", ["version": declV, "reason": "min_rating changed", "declaration": declDict(d)])
        host.close()
    }
    func propLater(_ pid: String) {
        setStatus(pid, .rejected)
        journalAdd("Решение", "Реинвестирование отложено.", pid)
        host.close()
    }

    // MARK: чат
    static let questions: [(String, String)] = [("Почему нельзя подождать?", "wait"), ("Почему эта бумага?", "why"), ("Что если оставить?", "keep")]
    static let reinvQuestions: [(String, String)] = [("Почему эта бумага?", "rwhy"), ("Сколько это даст?", "rgain"), ("Что если не реинвестировать?", "rlater")]
    /// Вопросы к решению: у замены бумаги и у реинвестирования купона они разные.
    func decisionQuestions(_ p: Proposal) -> [(String, String)] { p.kind == .down ? Self.questions : Self.reinvQuestions }
    func answer(_ code: String) -> String {
        let down = pending.first(where: { $0.kind == .down })
        if code.hasPrefix("r") || down == nil, let p = pending.first(where: { $0.kind == .reinv }), let r = liveReinv(p) {
            let b = B(r.bid)
            switch code {
            case "rwhy", "why":
                return "Из бумаг портфеля \(b.name) даёт самую высокую доходность — \(pct(market.ytm(b))) — и после покупки доля компании остаётся в пределах лимита \(num(decl?.max_issuer_share_pct ?? 10, 0))%."
            case "rgain":
                return "На \(rub(r.spent)) покупаю \(r.q) шт. \(b.name). Доходность портфеля после налога: \(pct(r.before.net)) → \(pct(r.after.net)), на счёте останется \(rub(r.cashAfter))."
            default:
                return "Деньги останутся на счёте и не будут приносить купонный доход. Я предложу реинвестировать снова, когда придёт следующий купон."
            }
        }
        guard let p = down, let k = liveCalc(p) else {
            return "Сейчас решений по вашим бумагам нет. Если что-то изменится, напишу."
        }
        let b = B(p.target), c = B(k.cid), mr = decl?.min_rating ?? "A-"
        switch code {
        case "wait": return "\(b.issuer) теперь ниже условия вашего профиля «рейтинг от \(mr)». Выход сейчас стоит \(rub(-k.exit)). Если рейтинг снизят ещё раз, выход обычно дорожает. Решение за вами."
        case "why": return "Искал бумаги, которые подходят вашему профилю и по дюрации близки к \(b.name), чтобы срок портфеля не сдвинулся. Из \(p.cands.count) вариантов у \(c.name) самая высокая доходность: \(pct(market.ytm(c)))."
        default: return "Бумага останется с рейтингом \(p.neu), условие профиля останется невыполненным, я буду напоминать. Можно изменить профиль на «рейтинг от \(p.neu)»."
        }
    }
    func askQ(_ code: String) {
        let q = (Self.questions + Self.reinvQuestions).first { $0.1 == code }?.0 ?? ""
        chat.append(ChatMsg(me: true, text: q, script: true))
        chat.append(ChatMsg(me: false, text: answer(code), script: true, core: true))
    }
    func chatLink(_ l: ChatLink) {
        switch l {
        case .onboarding: startOnboarding()
        case .account: openAccount()
        case .orders: open(.orders)
        case .product: openStrategy()
        case .decision(let id): openDecision(id)
        case .ask(let t): chatSend(t)
        }
    }
    /// Шаг сценария быстрых ответов: реплика клиента, мгновенный ответ агента и новый набор вариантов.
    func chatScript(_ user: String, _ reply: String, menu: String? = nil, core: Bool = false, link: ChatLink? = nil) {
        chat.append(ChatMsg(me: true, text: user, script: true))
        chat.append(ChatMsg(me: false, text: reply, script: true, core: core, link: link))
        if let menu { chatMenu = menu }
    }
    /// Сводка по портфелю агента из расчётного ядра.
    func portfolioSummary() -> (String, ChatLink?) {
        guard let a = acc, let m = metrics() else {
            return ("Портфеля пока нет. Чтобы собрать, ответьте на пять вопросов.", .onboarding)
        }
        let gain = m.val - a.dep
        return ("В портфеле \(m.count) \(plural(m.count, ["облигация", "облигации", "облигаций"])) на \(rub(m.val)). Результат с момента покупки: \(srub(gain)). Доходность к погашению после налога и комиссий — \(pct(m.net)), средний рейтинг \(m.avg), дюрация \(num(m.dur)) года." + (pending.isEmpty ? "" : " Одно решение ждёт вашего ответа."), .account)
    }
    func payoutsSummary() -> (String, ChatLink?) {
        let ps = payments().prefix(4)
        guard !ps.isEmpty else { return ("Выплат пока нет: сначала нужно собрать портфель.", .onboarding) }
        let lines = ps.map { "— \($0.label): \($0.bond.name), \(rub($0.amount))" }.joined(separator: "\n")
        let policy = decl?.coupon_policy == "payout" ? "Купоны выплачиваются на карту." : "Купоны реинвестируются."
        return ("Ближайшие купоны:\n\(lines)\n\(policy)", .account)
    }
    public func chatSend(_ raw: String) {
        let t = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }
        // Ручной ввод и уточняющая кнопка завершают прежнее подменю. После ответа
        // интерфейс покажет новые контекстные действия или вход в первый уровень тем.
        chatMenu = "root"
        if be.enabled {
            guard accountUser != nil, !pinLocked else { return }
            // A saved authenticated session can send immediately while background refresh is running.
            beChat(t)
            return
        }
        chat.append(ChatMsg(me: true, text: t))
        if t.hasPrefix("/") {
            chat.append(ChatMsg(me: false, text: "Для команд портфеля подключитесь к серверу и выберите счёт."))
            return
        }
        let l = t.lowercased()
        let code: String? = rxHas(l, "подожд|ждать|позже") ? "wait" : rxHas(l, "почему|именно") ? "why" : rxHas(l, "остав|не прода") ? "keep" : nil
        if let code, !pending.isEmpty { chat.append(ChatMsg(me: false, text: answer(code), core: true)); return }
        chat.append(localAgent(l))
    }

    /// Ответ агента без бэкенда: поиск по демо-рынку, стратегия по ядру, заявки — только через песочницу.
    private func localAgent(_ l: String) -> ChatMsg {
        if rxHas(l, "куп|прода|заявк|распоряж") {
            return ChatMsg(me: false, text: "Нет связи с сервером — заявки сейчас недоступны.")
        }
        if rxHas(l, "стратег|цел|срок|сколько|доходн") {
            let years = rxMatch(l, "\\b(\\d{1,2})\\s*(год|лет)").flatMap { Int($0[1]) } ?? 3
            let months = [12, 24, 36, 60].min { abs($0 - years * 12) < abs($1 - years * 12) } ?? 36
            let m = quote(1_000_000, months).1
            return ChatMsg(me: false, text: "На \(yearsTxt(months)) при 1 000 000 ₽ соберу портфель из \(m.count) облигаций: \(pct(m.net)) в год после комиссий, средний рейтинг \(m.avg), дюрация \(num(m.dur)) года.", core: true, link: acc == nil ? .onboarding : .account)
        }
        var list = UNIVERSE.filter { !$0.qual }
        if rxHas(l, "офз|гос") { list = list.filter(\.gov) }
        if rxHas(l, "корпор") { list = list.filter { !$0.gov } }
        if rxHas(l, "\\baa\\b|от aa|аа") { list = list.filter { rIdx(market.rat($0)) <= 3 } }
        if let y = rxMatch(l, "20[23]\\d").flatMap({ Int($0[0]) }) { list = list.filter { (Int($0.mat.prefix(4)) ?? 0) <= y } }
        let top = list.sorted { market.ytm($0) > market.ytm($1) }.prefix(5)
        guard !top.isEmpty else { return ChatMsg(me: false, text: "Под такие условия ничего нет. Увеличьте срок или снизьте рейтинг.") }
        let rows: [[JSONCell]] = top.map { [.s($0.name), .s(matTxt($0)), .s(pct(market.ytm($0))), .s(market.rat($0))] }
        let table = BTable(title: "Облигации", columns: ["Выпуск", "Погашение", "Доходность", "Рейтинг"], rows: rows, notes: nil)
        return ChatMsg(me: false, text: "Нашёл \(list.count) выпусков, вот самые доходные.", table: table)
    }

    // MARK: выплаты
    func payments() -> [Payment] {
        guard let a = acc else { return [] }
        let cal = Calendar(identifier: .gregorian)
        let base = cal.startOfDay(for: Date())
        return a.hold.enumerated().map { i, h in
            let b = B(h.id)
            let dt = cal.date(byAdding: .day, value: (i * 13) % 45 + 4, to: base)!
            let c = cal.dateComponents([.day, .month], from: dt)
            return Payment(bond: b, date: dt, amount: Double(h.qty) * b.coupon * 10 / Double(b.freq), label: "\(c.day!) \(MSH[c.month! - 1])")
        }.sorted { $0.date < $1.date }
    }
    /// График купонов счёта агента на `months` месяцев вперёд: первая выплата — как в «Выплатах», дальше по частоте бумаги.
    public func payoutSchedule(months: Int) -> [AgentPayout] {
        guard let a = acc else { return [] }
        let cal = Calendar(identifier: .gregorian)
        let end = cal.date(byAdding: .month, value: months, to: cal.startOfDay(for: Date()))!
        var out: [AgentPayout] = []
        for p in payments() {
            let h = a.hold.first { $0.id == p.bond.id }
            guard let h else { continue }
            let step = 12 / max(p.bond.freq, 1)
            var dt = p.date, k = 0
            while dt < end {
                out.append(AgentPayout(date: dt, amount: Double(h.qty) * p.bond.coupon * 10 / Double(p.bond.freq), bondId: p.bond.id, bondName: p.bond.name))
                k += 1
                dt = cal.date(byAdding: .month, value: step * k, to: p.date)!
            }
        }
        return out.sorted { $0.date < $1.date }
    }
}
