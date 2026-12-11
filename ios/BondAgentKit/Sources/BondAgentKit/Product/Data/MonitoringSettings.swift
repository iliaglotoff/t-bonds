import Foundation

/// Explicit v1 DTOs. These are drafts, never permissions to send an order.
struct BMonitoringSettings: Codable, Equatable {
    struct Categories: Codable, Equatable {
        var orders = true
        var portfolio_risk = true
        var ratings = true
        var issuer_news = true
        var payments = true
        var free_cash = false
        var data_availability = true
    }
    struct Schedule: Codable, Equatable {
        var portfolio_minutes = 15
        var orders_minutes = 2
        var news_minutes = 60
        var timezone = "Europe/Moscow"
        var digest_enabled = false
        var digest_time = "09:00"
        var quiet_hours_enabled = true
        var quiet_start = "22:00"
        var quiet_end = "08:00"
    }
    struct Thresholds: Codable, Equatable {
        var issuer_share_pct = 10
        var price_change_pct = 3
        var free_cash_rub = 10_000
        var stale_after_minutes = 60
        var reminder_days = 7
        var cooldown_minutes = 60
    }
    struct Permissions: Codable, Equatable {
        var analyze = false
        var prepare_proposals = false
        var daily_ai_budget_rub = 0
    }
    var enabled = false
    var categories = Categories()
    var schedule = Schedule()
    var thresholds = Thresholds()
    var permissions = Permissions()
    var push_enabled = false
    var hide_sensitive = true

    var validationMessage: String? {
        if schedule.quiet_hours_enabled && schedule.quiet_start == schedule.quiet_end {
            return "Начало и конец тихих часов должны отличаться."
        }
        if TimeZone(identifier: schedule.timezone) == nil { return "Выберите часовой пояс." }
        if permissions.prepare_proposals && !permissions.analyze {
            return "Для предложений нужно разрешить анализ."
        }
        return nil
    }
}

struct BMonitoringSettingsResponse: Decodable, Equatable {
    let account_id: String
    let environment: String
    let revision: Int
    let updated_at: Double
    let settings: BMonitoringSettings
    let activation_status: String
    let background_active: Bool
    var background_available: Bool? = nil
    let push_available: Bool
    let confirmation_required: Bool
    let autonomous_trading: Bool
    let note: String
}

struct BMonitoringSettingsUpdate: Encodable {
    let revision: Int
    let settings: BMonitoringSettings
    var start_monitoring: Bool? = nil
}

struct BTestAlert: Decodable {
    let event_id: String
    let deliver_after: Double
}
