import SwiftUI
import BondAgentKit
import UIKit

// Состояние оболочки: то, что в настоящем приложении принадлежит Т-Инвестициям.
// Навигация по вкладкам, деньги на счетах, лента операций, избранное, тосты и уведомления.
// Реализует AgentHost — единственное, через что продукт обращается к приложению.

enum AppTab: Hashable, Codable {
    case portfolio, buy, pulse, chat, profile

    var isSelectable: Bool { self != .pulse }
}

/// Маршруты оболочки: экраны продукта и собственные экраны Т-Инвестиций.
enum Route: Hashable {
    case agent(AgentScreen)
    case bonds, bond(String), smart, marketList(String), operations, analytics, favorites
}

/// Запись в истории операций по счетам.
struct Op: Identifiable, Codable {
    var id = UUID()
    let date: Date
    let kind: OpKind
    let title: String
    let account: String
    let amount: Double
    var note: String? = nil
    var bond: String? = nil
}

struct PushMsg: Identifiable {
    let id = UUID()
    var title: String? = nil
    let text: String
    let pid: String?
    /// Экран продукта, который открывается по нажатию вместо счёта агента.
    var screen: AgentScreen? = nil
}

@MainActor
final class HostStore: ObservableObject, AgentHost {
    weak var session: AppStore?
    // MARK: навигация
    @Published var tab: AppTab = .portfolio
    @Published var buyPath: [Route] = []
    @Published var portfolioPath: [Route] = []
    @Published var chatPath: [Route] = []
    @Published var profilePath: [Route] = []

    // MARK: деньги, операции, избранное
    /// Свободные рубли на брокерском счёте и на карте, с которой его пополняют.
    @Published var broker = 250_000.0 { didSet { session?.schedulePersistence() } }
    @Published var black = 85_000.0 { didSet { session?.schedulePersistence() } }
    @Published var ops: [Op] = HostStore.seedOps { didSet { session?.schedulePersistence() } }
    @Published var favs: [String] = [] { didSet { session?.schedulePersistence() } }

    // MARK: сообщения и пульт демо
    @Published var toastText: String? = nil
    @Published var pushMsg: PushMsg? = nil
    @Published var showDemo = false
    /// Шторка «Пополнить»: открывается с главной и из настроек счёта агента.
    @Published var topUpSheet = false

    static let brokerName = "Брокерский счет"
    static func day(_ y: Int, _ m: Int, _ d: Int) -> Date {
        var c = Calendar(identifier: .gregorian); c.timeZone = TimeZone(identifier: "Europe/Moscow")!
        return c.date(from: DateComponents(year: y, month: m, day: d, hour: 12))!
    }
    /// Сегодня по часам устройства: операции датируются моментом, когда они произошли.
    static var today: Date { Date() }
    /// История брокерского счёта до демо: три пополнения, в сумме 250 000 ₽. Даты — относительно сегодняшнего дня.
    static var seedOps: [Op] {
        let now = Date()
        func ago(_ d: Int) -> Date { now.addingTimeInterval(-Double(d) * 86_400) }
        return [Op(date: ago(16), kind: .topup, title: "Пополнение счёта", account: brokerName, amount: 50_000),
                Op(date: ago(62), kind: .topup, title: "Пополнение счёта", account: brokerName, amount: 80_000),
                Op(date: ago(125), kind: .topup, title: "Пополнение счёта", account: brokerName, amount: 120_000)]
    }

    /// Нижнее меню скрыто на карточке бумаги, странице стратегии и в чате агента.
    var showTabBar: Bool {
        switch tab {
        case .chat: return !(chatPath.last.map { Self.hidesTabBar($0, in: .chat) } ?? false)
        case .buy: return !(buyPath.last.map { Self.hidesTabBar($0, in: .buy) } ?? false)
        default: return true
        }
    }

    /// Экран без нижнего меню. По маршруту, а не по тому, что открыто сейчас: экран с первого кадра
    /// верстается в своей окончательной высоте и не растягивается после анимации перехода.
    static func hidesTabBar(_ route: Route, in tab: AppTab) -> Bool {
        switch (tab, route) {
        case (.chat, .agent(.chat)), (.buy, .bond), (.buy, .agent(.strategy)), (.buy, .agent(.chat)): return true
        default: return false
        }
    }

    func selectTab(_ t: AppTab) {
        guard t.isSelectable else { return }
        if tab == t {
            switch t {
            case .buy: buyPath = []
            case .portfolio: portfolioPath = []
            case .chat: chatPath = []
            case .profile: profilePath = []
            case .pulse: break
            }
        } else { tab = t }
    }
    private func go(_ r: Route) {
        switch tab {
        case .buy: buyPath.append(r)
        case .portfolio: portfolioPath.append(r)
        case .chat: chatPath.append(r)
        case .profile: profilePath.append(r)
        case .pulse: break
        }
    }
    func pushTap() {
        guard let p = pushMsg else { return }
        pushMsg = nil
        if let screen = p.screen { open(screen); return }
        show(p.pid.map { [.account, .decision($0)] } ?? [.account])
    }
    func topUp(_ amount: Double) {
        broker += amount; black = max(black - amount, 0)
        ops.insert(Op(date: HostStore.today, kind: .topup, title: "Пополнение счёта", account: HostStore.brokerName, amount: amount), at: 0)
        toast("Счёт пополнен на \(rub(amount))")
    }
    func reset() {
        tab = .portfolio; buyPath = []; portfolioPath = []; chatPath = []; profilePath = []
        broker = 250_000; black = 85_000; ops = HostStore.seedOps; favs = []
        pushMsg = nil; topUpSheet = false; showDemo = false; toastText = nil
    }

    struct Snapshot: Codable {
        let tab: AppTab
        let broker: Double
        let black: Double
        let ops: [Op]
        let favorites: [String]
    }
    func exportState() -> Data? {
        try? JSONEncoder().encode(Snapshot(tab: tab, broker: broker, black: black, ops: ops, favorites: favs))
    }
    func restoreState(_ data: Data?) {
        guard let data else { reset(); return }
        guard let state = try? JSONDecoder().decode(Snapshot.self, from: data) else { return }
        // Navigation belongs to the current session, even when an older snapshot arrives.
        broker = state.broker; black = state.black; ops = state.ops; favs = state.favorites
    }

    // MARK: AgentHost

    func openPayIn() { topUpSheet = true }

    func open(_ screen: AgentScreen) {
        pushMsg = nil
        // Чат из каталога открывается поверх него, из остальных мест — во вкладке «Чат».
        if screen == .chat {
            if tab == .buy { if buyPath.last != .agent(.chat) { buyPath.append(.agent(.chat)) } }
            else { tab = .chat; chatPath = [.agent(.chat)] }
            return
        }
        go(.agent(screen))
    }
    func show(_ stack: [AgentScreen]) {
        pushMsg = nil
        let routes = stack.map { Route.agent($0) }
        switch stack.first {
        case .strategy?: tab = .buy; buyPath = routes
        case .chat?: tab = .chat; chatPath = routes
        case .account?, .decision?, .profile?: buyPath = []; tab = .portfolio; portfolioPath = routes
        case .orders?, .settings?, .loginSettings?, .knowledge?, .developer?, .modelSettings?, .tradingSettings?, .monitoringSettings?, .monitoringAlert?, .sandboxPortfolio?, .profileKinds?, .profileKind?, .bondCard?: routes.forEach { go($0) }
        case nil: break
        }
    }
    func close() {
        switch tab {
        case .buy: if !buyPath.isEmpty { buyPath.removeLast() }
        case .portfolio: if !portfolioPath.isEmpty { portfolioPath.removeLast() }
        case .chat: if !chatPath.isEmpty { chatPath.removeLast() }
        case .profile: if !profilePath.isEmpty { profilePath.removeLast() }
        case .pulse: break
        }
    }
    func openBond(_ id: String) {
        if tab == .buy { buyPath.append(.bond(id)) } else { tab = .buy; buyPath = [.bond(id)] }
    }
    func openCatalog() { tab = .buy; buyPath = [] }

    var freeCash: Double { broker }
    func record(_ op: AgentOperation) {
        ops.insert(Op(date: HostStore.today, kind: op.kind, title: op.title, account: AppStore.agentName, amount: op.amount, bond: op.bond), at: 0)
    }

    func isFavorite(_ key: String) -> Bool { favs.contains(key) }
    func toggleFavorite(_ key: String) {
        if let i = favs.firstIndex(of: key) { favs.remove(at: i); toast("Убрано из избранного") }
        else { favs.insert(key, at: 0); toast("Добавлено в избранное") }
    }

    func toast(_ text: String) {
        toastText = text
        Task { try? await Task.sleep(nanoseconds: 1_600_000_000); if self.toastText == text { self.toastText = nil } }
    }
    func notify(_ text: String, decision: String?) {
        present(PushMsg(text: text, pid: decision))
    }
    func notify(title: String, text: String, open screen: AgentScreen) {
        present(PushMsg(title: title, text: text, pid: nil, screen: screen))
    }
    private func present(_ p: PushMsg) {
        pushMsg = p
        UINotificationFeedbackGenerator().notificationOccurred(.warning)
        Task { try? await Task.sleep(nanoseconds: 7_000_000_000); if self.pushMsg?.id == p.id { self.pushMsg = nil } }
    }
}
