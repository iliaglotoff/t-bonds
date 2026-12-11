import SwiftUI

// Окно операции — как в Т‑Инвестициях: «Закрыть» и дата в шапке цвета бумаги, логотип, название,
// сумма и счёт; у сделки ниже количество, цена, НКД, комиссия, результат и сами сделки на бирже.
// Размеры и цвета сняты со снимков Т‑Инвестиций.

/// Тексты окна — отдельно от экрана, чтобы их проверяли тесты.
enum OperationDetail {
    private static func date(_ iso: String?) -> Date? {
        guard let iso else { return nil }
        let fractional = ISO8601DateFormatter(); fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return fractional.date(from: iso) ?? ISO8601DateFormatter().date(from: iso)
    }

    private static func format(_ iso: String?, _ pattern: String, _ timeZone: TimeZone) -> String? {
        guard let date = date(iso) else { return nil }
        let f = DateFormatter()
        f.locale = Locale(identifier: "ru_RU"); f.timeZone = timeZone; f.dateFormat = pattern
        return f.string(from: date)
    }

    /// Шапка: «28 ноября 2026 · 22:11».
    static func header(_ iso: String?, timeZone: TimeZone = .current) -> String {
        format(iso, "d MMMM yyyy · HH:mm", timeZone) ?? ""
    }

    /// Строка сделки: «28 ноября · 22:11».
    static func tradeTime(_ iso: String?, timeZone: TimeZone = .current) -> String {
        format(iso, "d MMMM · HH:mm", timeZone) ?? ""
    }

    /// Подпись под названием: вид бумаги.
    static func category(_ type: String?) -> String? {
        switch type {
        case "bond": return "ОБЛИГАЦИИ"
        case "share": return "АКЦИИ"
        case "etf": return "ФОНДЫ"
        case "futures": return "ФЬЮЧЕРСЫ"
        case "option": return "ОПЦИОНЫ"
        default: return nil
        }
    }

    /// «1 сделка», «2 сделки», «5 сделок».
    static func tradesTitle(_ count: Int) -> String { "\(count) \(plural(count, ["сделка", "сделки", "сделок"]))" }

    /// Строки сделки: количество, цена, НКД, комиссия, результат. У комиссии и пополнения строк нет.
    static func rows(_ d: BDeal) -> [Row] {
        guard dealCategory(d) == "trade" else { return [] }
        let sell = (d.kind ?? "").lowercased().hasPrefix("продажа")
        var rows: [Row] = []
        if let quantity = d.quantity, quantity > 0 { rows.append(Row(label: "Количество", value: "\(quantity) шт")) }
        if let price = d.price { rows.append(Row(label: sell ? "Цена продажи" : "Цена покупки", value: rubT(price))) }
        if let accrued = d.accrued_rub { rows.append(Row(label: "НКД", value: rubT(accrued))) }
        if let fee = d.fee_rub { rows.append(Row(label: "Комиссия", value: rubT(fee), help: .fee)) }
        if let result = operationResultText(d) {
            rows.append(Row(label: "Общий результат", value: result, help: .result, positive: (d.result_rub ?? 0) > 0))
        }
        return rows
    }

    struct Row: Equatable, Identifiable {
        let label: String
        let value: String
        var help: Help? = nil
        /// nil — обычная белая строка; иначе зелёная или красная.
        var positive: Bool? = nil
        var id: String { label }
    }

    enum Help: String, Identifiable {
        case fee, result
        var id: String { rawValue }
        var title: String { self == .fee ? "Комиссия" : "Общий результат" }
        var text: String {
            switch self {
            case .fee: return "Комиссия брокера за сделку. Она списывается отдельной операцией и в сумму сделки не входит."
            case .result: return "Разница между суммой продажи и суммой, за которую эти бумаги были куплены. Комиссии в результат не входят."
            }
        }
    }
}

struct OperationDetailView: View {
    let deal: BDeal
    let account: String
    @Environment(\.dismiss) private var dismiss
    @State private var help: OperationDetail.Help?

    private enum Tone {
        static let muted = Color(hex: 0x9B9FA8)
        static let line = Color(hex: 0x262626)
        static let green = Color(hex: 0x01DB34)
        static let red = Color(hex: 0xF6595A)
    }

    private var category: String { dealCategory(deal) }
    private var money: Bool { deal.logo == nil && ["money_in", "money_out"].contains(category) }
    /// Шапка красится в цвет бумаги; у пополнения и вывода она тёмно-серая, чёрный цвет бренда остаётся чёрным.
    private var headerColor: Color {
        if money { return Color(hex: 0x181818) }
        guard let color = deal.logo_color, !color.isEmpty, color.lowercased() != "#000000" else { return .black }
        return brandTint(color)
    }

    var body: some View {
        VStack(spacing: 0) {
            ZStack {
                HStack {
                    Button { dismiss() } label: { Text("Закрыть").font(.app(17)).foregroundStyle(.white) }
                        .buttonStyle(.plain)
                    Spacer()
                }
                Text(OperationDetail.header(deal.time)).font(.app(17)).foregroundStyle(.white).lineLimit(1)
                    .minimumScaleFactor(0.75).padding(.horizontal, 80)   // не наезжает на «Закрыть» на узком экране
            }
            .padding(.horizontal, 21).frame(height: 31.5).padding(.bottom, 6.5)
            .frame(maxWidth: .infinity).background(headerColor.ignoresSafeArea(edges: .top))
            ScrollView {
                VStack(spacing: 0) {
                    summary
                    divider.padding(.top, 23)
                    ForEach(OperationDetail.rows(deal)) { row in detailRow(row); divider }
                    if let trades = deal.trades, !trades.isEmpty, category == "trade" {
                        Text(OperationDetail.tradesTitle(trades.count)).font(.app(20, .bold))
                            .frame(maxWidth: .infinity, alignment: .leading).padding(.top, 41).padding(.bottom, 13.3)
                        ForEach(Array(trades.enumerated()), id: \.offset) { _, trade in
                            HStack(spacing: 8) {
                                Text(OperationDetail.tradeTime(trade.time)).foregroundStyle(Tone.muted)
                                Spacer(minLength: 8)
                                Text("\(trade.quantity) шт по \(rubT(trade.price))").foregroundStyle(.white)
                            }
                            .font(.app(14)).lineLimit(1).frame(height: 47)
                            divider
                        }
                    }
                }
                .padding(.horizontal, 15.5).padding(.bottom, 24)
            }
            .scrollIndicators(.hidden)
        }
        .background(Color.black.ignoresSafeArea())
        .preferredColorScheme(.dark)
        .sheet(item: $help) { topic in
            NoticeSheet(title: topic.title, lines: [topic.text]) { help = nil }
        }
    }

    private var divider: some View { Rectangle().fill(Tone.line).frame(height: 0.7) }

    private var summary: some View {
        VStack(spacing: 0) {
            Group {
                if deal.logo != nil || !["money_in", "money_out", "fee", "tax"].contains(category) {
                    BondLogo(logo: deal.logo, color: deal.logo_color, name: deal.name ?? deal.kind ?? "", size: 38)
                } else {
                    OperationIcon(kind: category, size: 38)
                }
            }
            .padding(.top, 35)
            // Длинное название остаётся в одну строку, как в Т‑Инвестициях: чуть ужимается и выходит к краям экрана.
            Text(operationTitle(deal)).font(.app(15.5, .bold)).multilineTextAlignment(.center).lineLimit(1)
                .minimumScaleFactor(0.82).padding(.horizontal, -9).padding(.top, 7.5)
            if let label = OperationDetail.category(deal.instrument_type) {
                Text(label).font(.app(12.2)).tracking(0.3).foregroundStyle(Tone.muted).padding(.top, 4)
            }
            Text(deal.amount.map(signedRub) ?? "").font(.app(23.5, .bold))
                .foregroundStyle((deal.amount ?? 0) > 0 ? Tone.green : .white).padding(.top, 26)
            Text(account).font(.app(13)).foregroundStyle(Tone.muted).padding(.top, -3.7)
        }
        .frame(maxWidth: .infinity)
    }

    private func detailRow(_ row: OperationDetail.Row) -> some View {
        HStack(spacing: 10) {
            Text(row.label).font(.app(15)).foregroundStyle(Tone.muted)
            if let topic = row.help {
                Button { help = topic } label: {
                    Text("?").font(.app(13, .bold)).foregroundStyle(Tone.muted)
                        .frame(width: 24.8, height: 24.8).background(Circle().fill(Color(hex: 0x1F1F21)))
                }
                .buttonStyle(.plain).accessibilityLabel("Что такое «\(row.label)»")
            }
            Spacer(minLength: 8)
            Text(row.value).font(.app(15))
                .foregroundStyle(row.positive.map { $0 ? Tone.green : Tone.red } ?? .white)
        }
        .lineLimit(1).frame(height: 49.4)
    }
}
