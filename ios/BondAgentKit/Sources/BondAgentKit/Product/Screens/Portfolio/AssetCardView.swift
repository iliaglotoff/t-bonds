import Charts
import SwiftUI

// Карточка облигации в виде карточки актива Т-Инвестиций: шапка с ISIN, вкладки «Детали», «Стакан», «Купоны»,
// цена и график по периодам, параметры выпуска и позиция на счёте. Данные — T‑Invest (свечи, стакан, события выпуска).

struct AssetCardView: View {
    @EnvironmentObject var s: AppStore
    let instrumentId: String

    var body: some View {
        AssetCardContents(instrumentId: instrumentId)
            .id("\(s.sessionGeneration)|\(s.tradingGeneration)|\(s.beSelected ?? "")|\(instrumentId)")
    }
}

private struct AssetCardContents: View {
    @EnvironmentObject var s: AppStore
    @Environment(\.dismiss) private var dismiss
    let instrumentId: String
    @State private var card: BBondCard?
    @State private var error: String?
    @State private var tab: AssetTab = .details
    @State private var period: AssetPeriod = .halfYear
    @State private var charts: [AssetPeriod: BBondChart] = [:]
    @State private var book: BBondOrderBook?

    var body: some View {
        VStack(spacing: 0) {
            header
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let c = card {
                        switch tab {
                        case .details: details(c)
                        case .book: orderBook(c)
                        case .coupons: coupons(c)
                        }
                    } else if let error {
                        Card(spacing: 12) {
                            Text(error).font(F.body).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
                            CardButton("Повторить") { Task { await load(force: true) } }
                        }
                        .padding(.top, 16)
                    } else {
                        ProgressView().tint(.white).frame(maxWidth: .infinity).padding(.top, 140)
                    }
                }
                .padding(.horizontal, 16).padding(.bottom, 120)
            }
            .scrollIndicators(.hidden)
            .refreshable {
                async let details: Void = load(force: true)
                async let chart: Void = loadChart(force: true)
                if tab == .book { await loadBook() }
                _ = await (details, chart)
            }
        }
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
        .overlay(alignment: .bottom) {
            if let c = card {
                FloatDock {
                    HStack(spacing: 10) {
                        if c.held_quantity ?? 0 > 0 {
                            SecondaryButton("Продать") { s.chatDraft = "Продай \(c.name) "; s.openAgentChat() }
                        }
                        PrimaryButton("Купить") { s.chatDraft = "Купи \(c.name) на "; s.openAgentChat() }
                    }
                }
            }
        }
        .task(id: s.overviewGeneration) { await load() }
        .task(id: period) { await loadChart() }
        .task(id: tab) {
            guard tab == .book else { return }
            while !Task.isCancelled {
                await loadBook()
                try? await Task.sleep(for: .seconds(5))
            }
        }
    }

    // MARK: загрузка

    private func load(force: Bool = false) async {
        error = nil
        do { card = try await s.screenRead(s.bondCardCache, resource: instrumentId, force: force) { try await $0.bondCard(instrumentId) } }
        catch is CancellationError { return }
        catch BackendError.http(404, _) { if card == nil { error = "Выпуск не найден" } }
        catch { if card == nil { self.error = "Не удалось загрузить облигацию" } }
    }

    private func loadChart(force: Bool = false) async {
        let p = period
        if let chart = try? await s.screenRead(s.bondChartCache, resource: instrumentId, period: p.rawValue, force: force, fetch: {
            try await $0.bondChart(instrumentId, period: p.rawValue)
        }) {
            charts[p] = chart
        }
    }

    private func loadBook() async {
        if let b = try? await s.call(contextBound: false, { try await $0.bondOrderBook(instrumentId) }) { book = b }
    }

    // MARK: шапка и вкладки

    private var header: some View {
        VStack(spacing: 0) {
            ZStack {
                VStack(spacing: 2) {
                    Text(card?.name ?? "").font(.app(17, .semibold)).lineLimit(1)
                    Text(card?.isin ?? "").font(.app(13)).foregroundStyle(T.muted)
                }
                .padding(.horizontal, 56)
                HStack {
                    Button { dismiss() } label: {
                        Image(systemName: "chevron.left").font(.system(size: 21, weight: .semibold)).foregroundStyle(.white)
                            .frame(width: 44, height: 44, alignment: .leading)
                    }
                    .buttonStyle(.plain).accessibilityLabel("Назад")
                    Spacer()
                }
            }
            .frame(height: 52).padding(.horizontal, 16)
            HStack(spacing: 24) {
                ForEach(AssetTab.allCases, id: \.self) { t in
                    Button { withAnimation(.easeOut(duration: 0.2)) { tab = t } } label: {
                        VStack(spacing: 8) {
                            Text(t.rawValue).font(.app(17, tab == t ? .semibold : .regular))
                                .foregroundStyle(tab == t ? .white : T.muted)
                            Rectangle().fill(tab == t ? Color.white : .clear).frame(height: 2)
                        }
                        .fixedSize()
                    }
                    .buttonStyle(.plain)
                }
                Spacer()
            }
            .padding(.horizontal, 16).padding(.top, 6)
            Rectangle().fill(Color.white.opacity(0.08)).frame(height: 1)
        }
        .background(Color.black)
    }

    // MARK: детали

    @ViewBuilder private func details(_ c: BBondCard) -> some View {
        HStack(alignment: .top, spacing: 14) {
            VStack(alignment: .leading, spacing: 4) {
                Text(c.price_rub.map { rubT($0) } ?? "—").font(.app(34, .bold))
                if let p = c.price_pct { Text("\(num(p, 2))% от номинала").font(.app(16, .medium)) }
                if let ch = charts[period]?.change_pct {
                    Text("\(ch >= 0 ? "+" : "")\(num(ch, 2))% \(period.caption)").font(.app(15)).foregroundStyle(ch >= 0 ? T.green : T.red)
                }
            }
            Spacer(minLength: 0)
            BondLogo(logo: c.logo, color: c.logo_color, name: c.name, size: 48)
        }
        .padding(.top, 16)
        chart
        periodPicker
        HStack(spacing: 10) {
            if let y = c.yield_pct { tile(pct(y, 2), "доходность к погашению") }
            if let r = c.coupon_rate_pct { tile(pct(r, 2), c.floating ? "плавающий купон" : "купон годовых") }
        }
        if let held = c.held_quantity, held > 0 { holding(c, held) }
        params(c)
    }

    private var chart: some View {
        let points = charts[period]?.points ?? []
        let values = points.map(\.price_pct)
        let lo = values.min() ?? 0, hi = values.max() ?? 1
        let pad = max((hi - lo) * 0.12, 0.05)
        return ZStack {
            if points.count >= 2 {
                Chart {
                    ForEach(Array(points.enumerated()), id: \.offset) { i, p in
                        LineMark(x: .value("t", i), y: .value("Цена", p.price_pct))
                            .foregroundStyle(.white).lineStyle(StrokeStyle(lineWidth: 2, lineJoin: .round))
                    }
                    RuleMark(y: .value("Начало", values[0]))
                        .foregroundStyle(.white.opacity(0.35)).lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 4]))
                }
                .chartXAxis(.hidden).chartYAxis(.hidden)
                .chartYScale(domain: (lo - pad)...(hi + pad))
                .chartXScale(domain: 0...(points.count - 1))
            } else if charts[period] != nil {
                Text("Сделок за период не было").font(F.body).foregroundStyle(T.muted)
            } else {
                ProgressView().tint(.white)
            }
        }
        .frame(height: 240).frame(maxWidth: .infinity)
        .padding(.horizontal, -16)
    }

    private var periodPicker: some View {
        HStack(spacing: 0) {
            ForEach(AssetPeriod.allCases, id: \.self) { p in
                Button { period = p } label: {
                    Text(p.label).font(.app(16, .semibold)).foregroundStyle(period == p ? .black : .white)
                        .frame(maxWidth: .infinity).frame(height: 40)
                        .background(period == p ? Color.white : .clear).clipShape(Capsule())
                }
                .buttonStyle(.plain)
            }
        }
        .padding(4).background(T.card).clipShape(Capsule())
    }

    private func tile(_ value: String, _ label: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(value).font(.app(20, .bold))
            Text(label).font(.app(13)).foregroundStyle(T.muted).lineLimit(1).minimumScaleFactor(0.85)
        }
        .padding(16).frame(maxWidth: .infinity, alignment: .leading)
        .background(T.card).clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
    }

    private func holding(_ c: BBondCard, _ held: Int) -> some View {
        Card(spacing: 0) {
            Text("В портфеле").font(F.h3).padding(.bottom, 4)
            KVRow(label: "Количество", value: "\(held) шт")
            if let v = c.held_value_rub { KVRow(label: "Стоимость", value: rubT(v)) }
            if let pnl = c.held_pnl_rub {
                KVRow(label: "Доход", value: gainBadge(pnl, c.held_pnl_pct ?? 0), valueColor: pnl == 0 ? T.muted : gainColor(pnl))
            }
        }
    }

    private func params(_ c: BBondCard) -> some View {
        Card(spacing: 0) {
            Text("О выпуске").font(F.h3).padding(.bottom, 4)
            KVRow(label: "Эмитент", value: c.issuer == "ОФЗ" ? "Минфин России" : c.issuer)
            if let d = c.maturity.flatMap(dmyOrNil) { KVRow(label: "Погашение", value: d) }
            if let d = c.offer_date.flatMap(dmyOrNil) { KVRow(label: c.offer_kind ?? "Оферта", value: d) }
            if let amount = c.next_coupon_rub, let d = c.next_coupon_date.flatMap(dmyOrNil) {
                KVRow(label: "Ближайший купон", value: "\(rubT(amount)) · \(d)")
            }
            if let n = c.coupons_per_year { KVRow(label: "Выплаты", value: payouts(n)) }
            if c.issuer == "ОФЗ" {
                KVRow(label: "Рейтинг", value: "Государство")
            } else if let r = c.rating {
                KVRow(label: "Рейтинг", value: [assetGrade(r), c.rating_agency.map(agency)].compactMap { $0 }.joined(separator: " · "))
            }
            if let n = c.nkd_rub { KVRow(label: "НКД", value: rubT(n)) }
            KVRow(label: "Номинал", value: rubT(c.nominal_rub))
            if c.amortization { KVRow(label: "Амортизация", value: "Есть") }
            if c.qualified_only { KVRow(label: "Доступ", value: "Квалифицированным инвесторам") }
            KVRow(label: "ISIN", value: c.isin)
        }
    }

    // MARK: стакан

    @ViewBuilder private func orderBook(_ c: BBondCard) -> some View {
        if let b = book {
            let asks = Array(b.asks.prefix(10)), bids = Array(b.bids.prefix(10))
            let top = max(asks.map(\.quantity).max() ?? 1, bids.map(\.quantity).max() ?? 1)
            if asks.isEmpty && bids.isEmpty {
                Text("Стакан пуст").font(F.body).foregroundStyle(T.muted).frame(maxWidth: .infinity).padding(.top, 60)
            } else {
                HStack {
                    Text("Покупка").foregroundStyle(T.green)
                    Spacer()
                    Text("Продажа").foregroundStyle(T.red)
                }
                .font(.app(15, .semibold)).padding(.top, 16)
                HStack(alignment: .top, spacing: 8) {
                    VStack(spacing: 4) { ForEach(bids, id: \.self) { level($0, top, bid: true, c) } }
                    VStack(spacing: 4) { ForEach(asks, id: \.self) { level($0, top, bid: false, c) } }
                }
                if let a = asks.first?.price_pct, let bd = bids.first?.price_pct {
                    KVRow(label: "Спред", value: "\(num(a - bd, 2)) п.п. · \(rubT((a - bd) * c.nominal_rub / 100))")
                        .padding(.top, 8)
                }
            }
        } else {
            ProgressView().tint(.white).frame(maxWidth: .infinity).padding(.top, 140)
        }
    }

    private func level(_ l: BBondOrderBook.Level, _ top: Int, bid: Bool, _ c: BBondCard) -> some View {
        let color = bid ? T.green : T.red
        return HStack {
            if bid {
                Text("\(l.quantity)").foregroundStyle(T.muted)
                Spacer()
                Text("\(num(l.price_pct, 2))%").foregroundStyle(color)
            } else {
                Text("\(num(l.price_pct, 2))%").foregroundStyle(color)
                Spacer()
                Text("\(l.quantity)").foregroundStyle(T.muted)
            }
        }
        .font(.app(15, .medium).monospacedDigit())
        .padding(.horizontal, 10).frame(height: 34)
        .background(alignment: bid ? .trailing : .leading) {
            GeometryReader { g in
                RoundedRectangle(cornerRadius: 8).fill(color.opacity(0.16))
                    .frame(width: g.size.width * CGFloat(l.quantity) / CGFloat(max(top, 1)))
                    .frame(maxWidth: .infinity, alignment: bid ? .trailing : .leading)
            }
        }
        .background(T.card).clipShape(RoundedRectangle(cornerRadius: 8))
    }

    // MARK: купоны

    @ViewBuilder private func coupons(_ c: BBondCard) -> some View {
        let list = c.coupons ?? []
        HStack(spacing: 10) {
            if let r = c.coupon_rate_pct { tile(pct(r, 2), c.floating ? "плавающий купон" : "купон годовых") }
            if let n = c.coupons_per_year { tile(payouts(n), "выплаты") }
        }
        .padding(.top, 16)
        if list.isEmpty {
            Text("Купонов до погашения нет").font(F.body).foregroundStyle(T.muted).frame(maxWidth: .infinity).padding(.top, 40)
        } else {
            Card(spacing: 0) {
                ForEach(Array(list.enumerated()), id: \.offset) { i, cp in
                    HStack {
                        Text(longDate(cp.date)).font(.app(16))
                        Spacer()
                        Text(cp.amount_rub.map { rubT($0) } ?? "не объявлен").font(.app(16, .medium))
                            .foregroundStyle(cp.amount_rub == nil ? T.muted : .white)
                    }
                    .padding(.vertical, 12)
                    if i < list.count - 1 { Divider().overlay(Color.white.opacity(0.06)) }
                }
            }
        }
    }

    private func longDate(_ iso: String) -> String {
        guard let d = ISO8601DateFormatter.dateOnly.date(from: String(iso.prefix(10))) else { return iso }
        return ruDate(d, "d MMMM yyyy")
    }

    private func payouts(_ n: Int) -> String {
        switch n {
        case 12: return "Раз в месяц"
        case 4: return "Раз в квартал"
        case 2: return "Раз в полгода"
        case 1: return "Раз в год"
        default: return "\(n) \(plural(n, ["раз", "раза", "раз"])) в год"
        }
    }

    /// «АО "Эксперт РА"» → «Эксперт РА».
    private func agency(_ raw: String) -> String {
        var s = raw.replacingOccurrences(of: "\"", with: "").replacingOccurrences(of: "«", with: "").replacingOccurrences(of: "»", with: "")
        for prefix in ["АО ", "ООО ", "ПАО "] where s.hasPrefix(prefix) { s.removeFirst(prefix.count) }
        return s.trimmingCharacters(in: .whitespaces)
    }
}

enum AssetTab: String, CaseIterable { case details = "Детали", book = "Стакан", coupons = "Купоны" }

enum AssetPeriod: String, CaseIterable {
    case day, week, month, halfYear = "6m", year, all
    var label: String {
        switch self {
        case .day: return "Д"
        case .week: return "Н"
        case .month: return "М"
        case .halfYear: return "6М"
        case .year: return "Г"
        case .all: return "Все"
        }
    }
    var caption: String {
        switch self {
        case .day: return "за день"
        case .week: return "за неделю"
        case .month: return "за месяц"
        case .halfYear: return "за 6 месяцев"
        case .year: return "за год"
        case .all: return "за 2 года"
        }
    }
}

/// «A+|ru|», «ruAA-», «AA-(RU)» → «A+», «AA-».
func assetGrade(_ raw: String) -> String {
    let up = raw.uppercased()
    for g in ["AAA", "AA+", "AA-", "AA", "A+", "A-", "BBB+", "BBB-", "BBB", "BB+", "BB-", "BB", "B+", "B-", "A", "B"] {
        if let r = up.range(of: g), up[r.upperBound...].first.map({ !"+-".contains($0) }) ?? true { return g }
    }
    return raw
}

/// «2027-10-26» → «26.10.2027»; пусто или не дата — nil.
func dmyOrNil(_ iso: String) -> String? {
    let p = iso.prefix(10).split(separator: "-")
    return p.count == 3 ? "\(p[2]).\(p[1]).\(p[0])" : nil
}
