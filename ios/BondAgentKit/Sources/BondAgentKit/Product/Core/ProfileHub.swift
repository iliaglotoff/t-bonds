import Foundation

/// Раздел «Профиль» нижнего меню без вёрстки: вкладки, плитки и то, что на них написано.
/// Устроен как профиль в Т-Инвестициях — «Настройки», «Профиль», «Инфо»; в плитках функции агента.
public enum ProfileHub {
    public enum Tab: String, CaseIterable, Identifiable {
        case settings, profile, info
        public var id: String { rawValue }
        public var title: String {
            switch self {
            case .settings: return "Настройки"
            case .profile: return "Профиль"
            case .info: return "Инфо"
            }
        }
    }

    /// Что открывает плитка.
    public enum Target: Equatable {
        case screen(AgentScreen)
        case investmentProfile
        case investorStatus
        case clearChat
        case demo
    }

    public struct Tile: Identifiable, Equatable {
        public let id: String
        public let title: String
        public let subtitle: String
        /// Имя знака SF Symbols в белом круге справа.
        public let icon: String
        /// Плитка ждёт действия клиента: подпись выделена.
        public var attention = false
        public let target: Target
    }

    /// Что раздел знает о клиенте, когда его открывают.
    public struct State: Equatable {
        public var online = false
        /// Название выбранного торгового режима; nil, пока сервер его не вернул.
        public var tradingMode: String?
        /// Клиент входит по биометрии: она есть на устройстве и не выключена.
        public var biometricLogin = false
        /// Как называется биометрия устройства.
        public var biometry = "Face ID"
        /// Название выбранной модели; nil, пока сервер его не вернул.
        public var model: String?
        /// Название инвестиционного профиля; nil — профиль не определён.
        public var profile: String?
        public var profileConfirmed = true
        public var qualified = false
        /// Название выбранного счёта; nil — счёт не выбран.
        public var account: String?
        public var otherAccounts = 0
        /// У хозяина есть демо-пульт.
        public var demo = false
        public init() {}
    }

    /// Сколько плиток вкладки ждут действия клиента: число в кружке на вкладке и в нижнем меню.
    public static func attention(_ tab: Tab, _ s: State) -> Int { tiles(tab, s).filter(\.attention).count }

    public static func statusName(qualified: Bool) -> String { qualified ? "Квалифицированный" : "Неквалифицированный" }

    public static func statusText(qualified: Bool) -> String {
        qualified
            ? "Агенту доступны все облигации, в том числе те, что продаются только квалифицированным инвесторам."
            : "Агент предлагает только облигации, которые можно купить без статуса квалифицированного инвестора."
    }

    public static func tiles(_ tab: Tab, _ s: State) -> [Tile] {
        switch tab {
        case .settings:
            var tiles = [
                Tile(id: "notifications", title: "Уведомления агента", subtitle: "Сделки и сигналы по счёту",
                     icon: "bell.fill", target: .screen(.monitoringSettings)),
                Tile(id: "login", title: "Вход и авторизация", subtitle: s.biometricLogin ? "Вход по \(s.biometry)" : "Вход по PIN",
                     icon: "lock.fill", target: .screen(.loginSettings)),
                Tile(id: "trading", title: "Торговый режим", subtitle: s.tradingMode ?? "Песочница или реальный счёт",
                     icon: "arrow.left.arrow.right", target: .screen(.tradingSettings)),
                Tile(id: "model", title: "Модель ИИ", subtitle: s.model ?? "Модель, которая отвечает в чате",
                     icon: "cpu.fill", target: .screen(.modelSettings)),
            ]
            if s.online {
                tiles.append(Tile(id: "chat", title: "Чат с агентом", subtitle: "Очистить историю",
                                  icon: "trash.fill", target: .clearChat))
            }
            return tiles
        case .profile:
            let profile: Tile
            if let name = s.profile {
                profile = Tile(id: "profile", title: "Инвестиционный профиль",
                               subtitle: s.profileConfirmed ? name : "\(name), ждёт подтверждения",
                               icon: "person.fill", attention: !s.profileConfirmed, target: .investmentProfile)
            } else {
                profile = Tile(id: "profile", title: "Инвестиционный профиль", subtitle: "Не определён, пройдите анкету",
                               icon: "person.fill", attention: true, target: .investmentProfile)
            }
            let account: String
            if let name = s.account { account = s.otherAccounts > 0 ? "\(name) и ещё \(s.otherAccounts)" : name }
            else { account = s.online ? "Счёт не выбран" : "Доступны после входа" }
            return [
                profile,
                Tile(id: "status", title: "Статус инвестора", subtitle: statusName(qualified: s.qualified),
                     icon: "checkmark.seal.fill", target: .investorStatus),
                Tile(id: "accounts", title: "Счета", subtitle: account, icon: "briefcase.fill", target: .screen(.settings)),
                Tile(id: "orders", title: "Заявки", subtitle: "Активные и история операций",
                     icon: "list.bullet", target: .screen(.orders)),
            ]
        case .info:
            var tiles = [
                Tile(id: "knowledge", title: "База знаний", subtitle: "Документы для ответов агента",
                     icon: "book.fill", target: .screen(.knowledge)),
                Tile(id: "developer", title: "Для разработчиков", subtitle: "Доступ к брокеру и ручная заявка",
                     icon: "wrench.and.screwdriver.fill", target: .screen(.developer)),
            ]
            if s.demo {
                tiles.append(Tile(id: "demo", title: "Демо-пульт", subtitle: "Сценарии для показа",
                                  icon: "play.fill", target: .demo))
            }
            return tiles
        }
    }
}

extension BAccount {
    /// Название счёта для строк и плиток: своё имя или последние цифры номера.
    public var title: String { name.isEmpty ? "Счёт ••••\(String(id.suffix(4)))" : name }
}

extension AppStore {
    /// Состояние раздела «Профиль»; `demo` хозяин выставляет сам.
    public var profileHubState: ProfileHub.State {
        var state = ProfileHub.State()
        state.online = beOnline
        state.tradingMode = beTradingMode.flatMap { mode in mode.options.first { $0.id == mode.selected }?.label }
        state.model = beModel.flatMap { model in model.options.first { $0.id == model.selected }?.title }
        state.biometricLogin = biometricLoginAvailable
        state.biometry = biometricKind.title
        state.profile = decl?.kind?.name
        state.profileConfirmed = decl?.confirmed != false
        state.qualified = decl?.qualified_investor == true
        state.account = beAccounts.first { $0.id == beSelected }?.title
        state.otherAccounts = state.account == nil ? 0 : max(beAccounts.count - 1, 0)
        return state
    }

    /// Сколько дел ждёт клиента в разделе «Профиль»: число на значке нижнего меню.
    public var profileAttention: Int {
        guard accountUser != nil else { return 0 }
        return ProfileHub.Tab.allCases.reduce(0) { $0 + ProfileHub.attention($1, profileHubState) }
    }
}
