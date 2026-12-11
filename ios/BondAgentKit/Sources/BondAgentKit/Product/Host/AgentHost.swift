import SwiftUI

// Граница между продуктом и приложением-хозяином.
// Продукт знает о хозяине только то, что описано в протоколе AgentHost.
// В демо протокол реализует оболочка (App/HostStore.swift), в Т-Инвестициях — адаптер к их сервисам.

/// Экраны продукта, которые хозяин умеет открыть в своей навигации.
public enum AgentScreen: Hashable {
    /// Главный экран продукта: страница о продукте, профиль или портфель.
    case strategy
    /// Счёт агента.
    case account
    /// Решение по портфелю.
    case decision(String)
    /// «Мой профиль»: тип профиля, ограничения и поручения агенту.
    case profile
    /// Какие бывают профили.
    case profileKinds
    /// Страница одного профиля.
    case profileKind(String)
    /// Чат с агентом.
    case chat
    /// Заявки и сделки песочницы.
    case orders
    /// «Счета»: выбор счёта агента, создание и пополнение.
    case settings
    /// «Вход и авторизация»: вход по Face ID вместо PIN.
    case loginSettings
    /// «База знаний»: поиск и загрузка документов.
    case knowledge
    /// «Для разработчиков»: инструменты брокера и ручная заявка.
    case developer
    case modelSettings
    case tradingSettings
    case monitoringSettings
    case monitoringAlert(String)
    /// Облигации на демо-счёте песочницы T-Invest: стоимость, график и позиции.
    case sandboxPortfolio
    /// Карточка облигации по «ТИКЕР_КЛАСС».
    case bondCard(String)
}

public enum OpKind: String, Codable { case deal = "Сделки", fee = "Комиссии", tax = "Налоги", coupon = "Дивиденды и купоны", topup = "Пополнения", withdraw = "Выводы", other = "Другое" }

/// Операция по счёту агента, о которой продукт сообщает в ленту операций хозяина.
public struct AgentOperation {
    public let kind: OpKind
    public let title: String
    /// Со знаком: расход отрицательный.
    public let amount: Double
    /// Идентификатор облигации, если операция по бумаге.
    public var bond: String? = nil
}

@MainActor
public protocol AgentHost: AnyObject {
    func exportState() -> Data?
    func restoreState(_ data: Data?)

    // MARK: навигация
    /// Открыть экран продукта поверх текущего экрана.
    func open(_ screen: AgentScreen)
    /// Открыть цепочку экранов продукта с корня раздела: например, счёт агента и решение в нём.
    func show(_ stack: [AgentScreen])
    /// Закрыть верхний экран продукта.
    func close()
    /// Открыть карточку облигации хозяина.
    func openBond(_ id: String)
    /// Вернуться в каталог.
    func openCatalog()

    // MARK: деньги и операции
    /// Свободные рубли клиента, которые можно предложить вложить.
    var freeCash: Double { get }
    /// Записать операцию по счёту агента в историю.
    func record(_ op: AgentOperation)
    /// Открыть сценарий пополнения или вывода денег хозяина.
    func openPayIn()

    // MARK: избранное
    func isFavorite(_ key: String) -> Bool
    func toggleFavorite(_ key: String)

    // MARK: сообщения клиенту
    /// Короткое сообщение внизу экрана.
    func toast(_ text: String)
    /// Уведомление от агента; `decision` — номер решения, которое нужно открыть по нажатию.
    func notify(_ text: String, decision: String?)
    /// Уведомление от агента с заголовком; по нажатию хозяин открывает `screen` (например, чат агента).
    func notify(title: String, text: String, open screen: AgentScreen)
}

extension AgentHost {
    /// Для хозяев без своего сценария пополнения.
    public func openPayIn() { toast("Пополнение пока недоступно") }
    public func exportState() -> Data? { nil }
    public func restoreState(_ data: Data?) {}
    /// Для хозяев, которые умеют только простые уведомления: заголовок и текст в одной строке.
    public func notify(title: String, text: String, open screen: AgentScreen) {
        notify(text.isEmpty ? title : "\(title)\n\(text)", decision: nil)
    }
}

/// Хозяин по умолчанию: ничего не делает. Нужен, чтобы продукт работал в превью и тестах без приложения.
@MainActor
final class NoHost: AgentHost {
    func open(_ screen: AgentScreen) {}
    func show(_ stack: [AgentScreen]) {}
    func close() {}
    func openBond(_ id: String) {}
    func openCatalog() {}
    var freeCash: Double { 0 }
    func record(_ op: AgentOperation) {}
    func isFavorite(_ key: String) -> Bool { false }
    func toggleFavorite(_ key: String) {}
    func toast(_ text: String) {}
    func notify(_ text: String, decision: String?) {}
}

// MARK: - Короткие вызовы для экранов продукта

extension AppStore {
    public static let agentName = "T-Bonds"

    func open(_ screen: AgentScreen) { host.open(screen) }
    func openActiveOrders() { ordersStartActive = true; host.open(.orders) }
    public func openAgentChat() { host.open(.chat) }
    /// Обзор T-Bonds: страница о продукте, профиль или портфель; tab — вкладка портфеля («Чат», «Мониторинг»…).
    public func openHub(tab: String? = nil) {
        if let tab, hasPortfolio { portfolioTab = tab }
        host.open(.strategy)
    }
    func openStrategy() { host.show([.strategy]) }
    /// Счёт клиента: с сервером — «Мои облигации» на данных T-Invest, без него — демо-счёт.
    public func openAccount() { host.show([beOnline ? .sandboxPortfolio : .account]) }
    func openDecision(_ id: String) { host.show([.account, .decision(id)]) }
    func openBond(_ id: String) { host.openBond(id) }
    /// Карточка облигации T‑Invest по «ТИКЕР_КЛАСС».
    func openAsset(_ instrumentId: String?) { if let id = instrumentId, !id.isEmpty { host.open(.bondCard(id)) } }
    public func showToast(_ t: String = "Не входит в прототип") { host.toast(t) }
    /// Уведомления не показываем, если клиент их выключил или поставил агента на паузу.
    private var pushAllowed: Bool { notificationsOn && !paused }
    func showPush(_ text: String, pid: String? = nil) { if pushAllowed { host.notify(text, decision: pid) } }
    func showPush(title: String, text: String, open screen: AgentScreen) { if pushAllowed { host.notify(title: title, text: text, open: screen) } }
    func openPayIn() { host.openPayIn() }
    func isFavorite(_ key: String) -> Bool { host.isFavorite(key) }
    func toggleFavorite(_ key: String) { host.toggleFavorite(key); objectWillChange.send() }

    /// Сделки из пакета заявок: покупки, продажи и одна строка комиссии.
    func recordOrders(_ orders: [Order]) {
        var fee = 0.0
        for o in orders {
            let b = B(o.bid), sum = Double(o.qty) * market.cost(b)
            fee += sum * CFG.comm
            host.record(AgentOperation(kind: .deal, title: "\(o.side == .buy ? "Покупка" : "Продажа") \(o.qty) шт. \(b.name)", amount: o.side == .buy ? -sum : sum, bond: b.id))
        }
        if fee > 0 { host.record(AgentOperation(kind: .fee, title: "Комиссия за операцию", amount: -fee)) }
    }
}

// MARK: - Что хозяин подключает у себя

/// Экран продукта по его идентификатору — для `navigationDestination` хозяина.
public struct AgentScreenView: View {
    let screen: AgentScreen
    public init(screen: AgentScreen) {
        self.screen = screen
    }
    public var body: some View {
        switch screen {
        case .strategy: ProductView()
        case .account: AccountView()
        case .decision(let id): DecisionView(pid: id)
        case .profile: ProfileHubView()
        case .profileKinds: ProfileKindsView()
        case .profileKind(let k): ProfileDetailsView(kind: ProfileKind(rawValue: k) ?? .rational)
        case .chat: ChatView()
        case .orders: OperationsScreen()
        case .settings: AgentSettingsView()
        case .loginSettings: LoginSettingsView()
        case .knowledge: KnowledgeScreen()
        case .developer: DeveloperToolsView()
        case .modelSettings: AgentPreferencesView(section: .model)
        case .tradingSettings: AgentPreferencesView(section: .trading)
        case .monitoringSettings: MonitoringSettingsView()
        case .monitoringAlert(let id): MonitoringAlertView(id: id)
        case .sandboxPortfolio: SandboxPortfolioView()
        case .bondCard(let id): AssetCardView(instrumentId: id)
        }
    }
}

/// Полноэкранные сценарии продукта: настройка портфеля и исполнение пакета заявок.
/// Хозяин вешает модификатор один раз на корневой экран.
struct AgentPresentation: ViewModifier {
    @EnvironmentObject var s: AppStore
    func body(content: Content) -> some View {
        content
            .fullScreenCover(item: $s.execCover) { _ in ExecView().environmentObject(s) }
            .fullScreenCover(isPresented: $s.onboarding) { OnboardingFlow().environmentObject(s) }
    }
}
extension View {
    public func agentPresentation() -> some View { modifier(AgentPresentation()) }
}
