import Foundation

enum PortfolioChatCommand: String, CaseIterable {
    case review = "/portfolio_review"
    case payouts = "/payout_calendar"
    case rebalance = "/rebalance_check"

    var title: String {
        switch self {
        case .review: "Состав портфеля и доли эмитентов"
        case .payouts: "Купоны на ближайшие 90 дней"
        case .rebalance: "Проверить ребалансировку"
        }
    }

    static func matching(_ input: String) -> [Self] {
        let prefix = input.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard prefix.hasPrefix("/") else { return [] }
        return allCases.filter { $0.rawValue.hasPrefix(prefix) }
    }
}
