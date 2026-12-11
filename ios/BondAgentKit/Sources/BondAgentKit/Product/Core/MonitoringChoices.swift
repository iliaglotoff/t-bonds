import Foundation

// Экран «Уведомления агента»: состояние уведомлений и значения, которые клиент выбирает из готовых вариантов.
// Сам счёт сервер сверяет всегда; здесь клиент решает, о каких событиях агент сообщает и когда.
// На экране только то, что сервер уже применяет; остальные поля настроек сохраняются как пришли.

/// Состояние уведомлений по счёту: ответ в шапке экрана и действие под ним.
struct MonitoringStatus: Equatable {
    enum Action: Equatable { case start, stop }
    let answer: String
    let caption: String
    let action: Action?

    /// activation — active, paused или draft с сервера; available — фоновая служба готова работать с этим счётом.
    init(activation: String, available: Bool, production: Bool, minutes: Int) {
        switch activation {
        case "active":
            answer = "Включены"
            caption = production ? "Сделки и недельные сигналы" : "Проверка \(MonitoringChoice.every(minutes))"
            action = .stop
        case "paused":
            answer = "Приостановлены"; caption = "Служба сейчас недоступна"; action = .stop
        default:
            answer = available ? "Выключены" : "Недоступны"
            caption = available ? "Агент не сообщает о событиях" : "Фоновые проверки недоступны"
            action = available ? .start : nil
        }
    }
}

/// Значение с готовыми вариантами: клиент выбирает строку в шторке, а не крутит счётчик.
enum MonitoringChoice: String, Identifiable, CaseIterable {
    case interval, issuerShare, reminder, freeCash, stale, cooldown
    var id: String { rawValue }

    /// Подпись строки на экране.
    var label: String {
        switch self {
        case .interval: return "Проверять счёт"
        case .issuerShare: return "Доля одной компании"
        case .reminder: return "Напомнить о выплате"
        case .freeCash: return "Свободные деньги"
        case .stale: return "Данные не обновлялись"
        case .cooldown: return "Повтор одного события"
        }
    }

    /// Заголовок шторки.
    var title: String {
        switch self {
        case .interval: return "Как часто проверять счёт"
        case .reminder: return "Когда напомнить о выплате"
        case .freeCash: return "Свободные деньги на счёте"
        case .stale: return "Данные счёта"
        default: return label
        }
    }

    /// Что означает значение, одной фразой под заголовком шторки.
    var caption: String {
        switch self {
        case .interval: return "Агент сверяет счёт в фоне и присылает пуш о новых событиях."
        case .issuerShare: return "Сообщим, когда бумаги одной компании займут больше этой доли счёта."
        case .reminder: return "Оферты и погашения по бумагам на счёте."
        case .freeCash: return "Сообщим, когда на счёте без дела лежит больше этой суммы."
        case .stale: return "Сообщим, если брокер не отдаёт свежие данные дольше этого времени."
        case .cooldown: return "Пуш об одном и том же событии не придёт чаще."
        }
    }

    var presets: [Int] {
        switch self {
        case .interval: return [5, 15, 30, 60]
        case .issuerShare: return [5, 10, 15, 20, 25]
        case .reminder: return [3, 7, 14, 30]
        case .freeCash: return [1_000, 5_000, 10_000, 50_000, 100_000]
        case .stale: return [30, 60, 180, 360]
        case .cooldown: return [30, 60, 180, 720, 1_440]
        }
    }

    var path: WritableKeyPath<BMonitoringSettings, Int> {
        switch self {
        case .interval: return \.schedule.portfolio_minutes
        case .issuerShare: return \.thresholds.issuer_share_pct
        case .reminder: return \.thresholds.reminder_days
        case .freeCash: return \.thresholds.free_cash_rub
        case .stale: return \.thresholds.stale_after_minutes
        case .cooldown: return \.thresholds.cooldown_minutes
        }
    }

    /// Строка нужна, только когда включено то, к чему она относится.
    func shown(_ settings: BMonitoringSettings) -> Bool {
        switch self {
        case .interval: return true
        case .issuerShare: return settings.categories.portfolio_risk
        case .reminder: return settings.categories.payments
        case .freeCash: return settings.categories.free_cash
        case .stale: return settings.categories.data_availability
        case .cooldown: return settings.push_enabled
        }
    }

    /// Варианты шторки: готовые и текущее значение, если раньше было задано своё.
    func options(current: Int) -> [Int] { Array(Set(presets + [current])).sorted() }

    func text(_ value: Int) -> String {
        switch self {
        case .interval: return Self.every(value)
        case .issuerShare: return "\(value)%"
        case .reminder: return "за \(value) \(plural(value, ["день", "дня", "дней"]))"
        case .freeCash: return "от \(rub(Double(value)))"
        case .stale: return Self.duration(value)
        case .cooldown: return value == 60 ? "раз в час" : value == 1_440 ? "раз в сутки" : "раз в \(Self.duration(value))"
        }
    }

    /// «30 минут», «1 час», «3 часа».
    static func duration(_ minutes: Int) -> String {
        guard minutes >= 60, minutes % 60 == 0 else { return "\(minutes) \(plural(minutes, ["минута", "минуты", "минут"]))" }
        let hours = minutes / 60
        return "\(hours) \(plural(hours, ["час", "часа", "часов"]))"
    }

    /// «каждые 15 минут», «каждый час», «каждые 3 часа».
    static func every(_ minutes: Int) -> String {
        if minutes == 60 { return "каждый час" }
        if minutes == 1 { return "каждую минуту" }
        return "каждые \(duration(minutes))"
    }
}
