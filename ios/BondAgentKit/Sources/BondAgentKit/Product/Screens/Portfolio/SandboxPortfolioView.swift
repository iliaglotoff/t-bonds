import SwiftUI
import UIKit

// «Мой портфель»: счёт клиента как карточка инструмента в Т-Инвестициях —
// вкладки «Детали» (стоимость, график, состав, позиции), «Чат», «Мониторинг» и «Операции».

/// Периоды графика и их значения для GET /v1/accounts/{id}/overview.
enum OverviewPeriod: String, CaseIterable, Identifiable {
    case day, week, month, m6 = "6m", year, all
    var id: String { rawValue }
    var title: String {
        switch self {
        case .day: return "День"
        case .week: return "Неделя"
        case .month: return "Месяц"
        case .m6: return "6 мес"
        case .year: return "Год"
        case .all: return "Всё"
        }
    }
    var caption: String {
        switch self {
        case .day: return "за день"
        case .week: return "за неделю"
        case .month: return "за месяц"
        case .m6: return "за 6 месяцев"
        case .year: return "за год"
        case .all: return "за всё время"
        }
    }
    var intraday: Bool { self == .day || self == .week }
}

// MARK: - Форматирование

/// Цвет дохода: зелёный, красный или серый у нуля.
func gainColor(_ v: Double) -> Color { v >= 0.005 ? T.green : v <= -0.005 ? T.red : T.muted }

/// «+1 185,4 ₽ · 0,12%»: рубли со знаком и процент без знака, как в Т-Инвестициях.
/// Границы оси Y: по данным, но не уже 2% от средней стоимости.
func chartRange(_ ys: [Double]) -> (Double, Double) {
    let lo = ys.min() ?? 0, hi = ys.max() ?? 0
    let minSpan = max(abs((lo + hi) / 2) * 0.02, 1)
    guard hi - lo < minSpan else { return (lo, hi) }
    let mid = (lo + hi) / 2
    return (mid - minSpan / 2, mid + minSpan / 2)
}

func gainText(_ rubles: Double, _ percent: Double) -> String {
    let r = (rubles * 100).rounded() / 100
    let money = abs(r) < 0.005 ? "0\u{00A0}₽" : signedRub(r)
    let p = (percent * 100).rounded() / 100
    let sign = p < 0 ? "−" : p > 0 ? "+" : ""
    return "\(money) · \(sign)\(num(abs(p), 2))%"
}

extension BOverviewPosition {
    var title: String { name ?? ticker ?? isin ?? figi ?? "Облигация" }
    var quantityText: String {
        let q = quantity == quantity.rounded() ? String(Int(quantity)) : num(quantity, 2)
        return "\(q) шт"
    }
    /// «22.06.2028» из «2028-06-22».
    var initials: String { bondInitials(title) }
    var tint: Color { brandTint(logo_color) }
}

/// Две буквы для круга без логотипа: «Биннофарм Групп 001Р-06» → «БГ».
func bondInitials(_ title: String) -> String {
    let words = title.split(separator: " ").filter { $0.first?.isLetter == true }
    let s = words.prefix(2).compactMap { $0.first.map(String.init) }.joined()
    return s.isEmpty ? String(title.prefix(1)) : s.uppercased()
}

/// Фирменный цвет «#00A651»; без него — нейтральный серый.
func brandTint(_ hex: String?) -> Color {
    guard var h = hex?.trimmingCharacters(in: .whitespaces), !h.isEmpty else { return Color(hex: 0x48484A) }
    if h.hasPrefix("#") { h.removeFirst() }
    guard h.count == 6, let v = UInt32(h, radix: 16) else { return Color(hex: 0x48484A) }
    return Color(hex: v)
}

/// «2028-06-22…» → «22.06.2028».
func shortDate(_ iso: String?) -> String? {
    guard let iso else { return nil }
    let parts = iso.prefix(10).split(separator: "-")
    guard parts.count == 3 else { return nil }
    return "\(parts[2]).\(parts[1]).\(parts[0])"
}

extension BOverview {
    /// Облигации в порядке Т‑Инвестиций: по названию, от А до Я.
    var positionsByName: [BOverviewPosition] { Self.byName(positions) }
    /// Все бумаги счёта, вместе с купленными в приложении брокера акциями и фондами, в том же порядке.
    var homeAssets: [BOverviewPosition] { Self.byName(positions + other_assets) }
    private static func byName(_ items: [BOverviewPosition]) -> [BOverviewPosition] {
        items.sorted { $0.title.localizedCaseInsensitiveCompare($1.title) == .orderedAscending }
    }
    /// Процент изменения за период от стоимости в начале периода.
    var changePct: Double {
        let base = series.first?.value ?? (total - change_period)
        return base > 0 ? change_period / base * 100 : 0
    }
}

/// Логотип эмитента с CDN T-Invest; без логотипа — инициалы на фирменном цвете.
struct PositionLogo: View {
    let p: BOverviewPosition
    var size: CGFloat = 44
    var body: some View { BondLogo(logo: p.logo, color: p.logo_color, name: p.title, size: size) }
}

/// Логотип облигации по данным сервера: картинка с CDN или инициалы на фирменном цвете.
struct BondLogo: View {
    let logo: String?
    var color: String? = nil
    let name: String
    var size: CGFloat = 44
    var body: some View {
        BrandLogo(logo: logo, size: size) { GeneratedLogo(name: name, color: color, size: size) }
            .accessibilityHidden(true)
    }
}

/// Название — биржевой код без слов («TCS70A10A1L8»): карточку бумаги получить не удалось.
func looksLikeInstrumentCode(_ name: String) -> Bool {
    name.count >= 6 && !name.contains(" ") && name.contains(where: \.isNumber)
        && name.allSatisfy { $0.isNumber || ($0.isLetter && $0.isUppercase && $0.isASCII) || $0 == "@" }
}

/// Аватар бумаги без логотипа. Рисуется из названия и всегда один и тот же для одной бумаги:
/// у названия — инициалы на его цвете, у биржевого кода — знак ценной бумаги.
struct GeneratedLogo: View {
    let name: String
    var color: String? = nil
    var size: CGFloat = 44

    private static let palette: [UInt32] = [0x2F6FDE, 0x1F9D8B, 0x7A5AF0, 0xC2573A, 0x2E8B57, 0xB8457A, 0x4A6FA5, 0x8A6D1F]
    /// Цвет по названию: одинаковый при каждом запуске (в отличие от hashValue).
    private var tint: Color { Self.tint(name: name, color: color) }
    /// Тот же цвет нужен и вне аватара, например доле бумаги на полосе структуры.
    static func tint(name: String, color: String?) -> Color {
        if let color, !color.isEmpty, color.lowercased() != "#000000" { return brandTint(color) }
        let sum = name.unicodeScalars.reduce(UInt32(7)) { ($0 &* 31) &+ $1.value }
        return Color(hex: palette[Int(sum % UInt32(palette.count))])
    }

    var body: some View {
        if looksLikeInstrumentCode(name) {
            // Коды фондов Т-Капитала начинаются с TCS — им жёлтый круг, как в Т-Инвестициях.
            let own = name.hasPrefix("TCS")
            Image(systemName: "doc.text.fill").font(.system(size: size * 0.4, weight: .semibold))
                .foregroundStyle(own ? T.ytext : Color.white)
                .frame(width: size, height: size).background(own ? T.yellow : tint)
        } else {
            Text(bondInitials(name)).font(.app(size * 0.34, .bold)).foregroundStyle(.white)
                .frame(width: size, height: size)
                .background(LinearGradient(colors: [tint, tint.opacity(0.72)], startPoint: .top, endPoint: .bottom))
        }
    }
}

// MARK: - График

/// Линия и заливка по точкам сервера; по оси X — время, если у всех точек оно есть.
private struct OverviewLine: Shape {
    let xs: [Double]
    let ys: [Double]
    let mn: Double
    let mx: Double
    var area = false
    static let inset: CGFloat = 14

    func path(in r: CGRect) -> Path {
        var p = Path()
        guard !ys.isEmpty else { return p }
        let span = mx - mn
        func pt(_ i: Int) -> CGPoint {
            let y = span < 1e-9 ? r.height / 2 : Self.inset + CGFloat((mx - ys[i]) / span) * (r.height - 2 * Self.inset)
            return CGPoint(x: r.width * CGFloat(xs[i]), y: y)
        }
        if ys.count == 1 {
            let y = pt(0).y
            p.move(to: CGPoint(x: 0, y: y)); p.addLine(to: CGPoint(x: r.width, y: y))
        } else {
            for i in ys.indices { if i == 0 { p.move(to: pt(i)) } else { p.addLine(to: pt(i)) } }
        }
        if area {
            p.addLine(to: CGPoint(x: ys.count == 1 ? r.width : pt(ys.count - 1).x, y: r.height))
            p.addLine(to: CGPoint(x: ys.count == 1 ? 0 : pt(0).x, y: r.height))
            p.closeSubpath()
        }
        return p
    }
}

/// Нормированные координаты X точек: по времени, а если время есть не у всех — по порядку.
private func normalizedX(_ series: [BPoint]) -> [Double] {
    let n = series.count
    guard n > 1 else { return Array(repeating: 0, count: n) }
    let dates = series.compactMap(\.date)
    if dates.count == n, let a = dates.first, let b = dates.last, b.timeIntervalSince(a) > 0 {
        let span = b.timeIntervalSince(a)
        return dates.map { min(max($0.timeIntervalSince(a) / span, 0), 1) }
    }
    return (0..<n).map { Double($0) / Double(n - 1) }
}

private struct OverviewChart: View {
    let series: [BPoint]
    let loading: Bool
    @Binding var touch: Int?

    var body: some View {
        let ys = series.map(\.value)
        let xs = normalizedX(series)
        // Шкала не уже 2% от стоимости: колебание в доли процента не должно выглядеть обвалом.
        let (mn, mx) = chartRange(ys)
        GeometryReader { g in
            let w = g.size.width, h = g.size.height
            let span = mx - mn
            let yOf: (Double) -> CGFloat = { v in span < 1e-9 ? h / 2 : OverviewLine.inset + CGFloat((mx - v) / span) * (h - 2 * OverviewLine.inset) }
            ZStack(alignment: .topLeading) {
                if let first = ys.first {
                    Path { p in p.move(to: CGPoint(x: 0, y: yOf(first))); p.addLine(to: CGPoint(x: w, y: yOf(first))) }
                        .stroke(Color(hex: 0x5A5A5E), style: StrokeStyle(lineWidth: 1, dash: [1.5, 3]))
                }
                OverviewLine(xs: xs, ys: ys, mn: mn, mx: mx, area: true)
                    .fill(LinearGradient(colors: [Color.white.opacity(0.16), Color.white.opacity(0)], startPoint: .top, endPoint: .bottom))
                OverviewLine(xs: xs, ys: ys, mn: mn, mx: mx)
                    .stroke(Color.white, style: StrokeStyle(lineWidth: 1.6, lineCap: .round, lineJoin: .round))
                if let i = touch, ys.indices.contains(i) {
                    let x = w * CGFloat(xs[i])
                    Path { p in p.move(to: CGPoint(x: x, y: 0)); p.addLine(to: CGPoint(x: x, y: h)) }
                        .stroke(Color.white.opacity(0.35), lineWidth: 1)
                    Circle().fill(Color.white).frame(width: 9, height: 9).position(x: x, y: yOf(ys[i]))
                }
                if !ys.isEmpty {
                    // Подписи оси Y: максимум и минимум периода.
                    VStack(alignment: .trailing) {
                        Text(rubT(mx.rounded())).padding(.top, 2)
                        Spacer()
                        if span >= 1e-9 { Text(rubT(mn.rounded())).padding(.bottom, 2) }
                    }
                    .font(.app(12)).foregroundStyle(T.muted)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .trailing)
                    .padding(.trailing, 16)
                    .allowsHitTesting(false)
                }
            }
            .opacity(loading ? 0.35 : 1)
            .overlay {
                if loading { ProgressView().tint(.white) }
                else if ys.isEmpty { Text("Нет данных за период").font(F.sm).foregroundStyle(T.muted) }
            }
            .contentShape(Rectangle())
            .gesture(DragGesture(minimumDistance: 12)
                .onChanged { v in
                    guard !ys.isEmpty, !loading, abs(v.translation.width) > abs(v.translation.height) || touch != nil else { return }
                    let fx = Double(min(max(v.location.x / max(w, 1), 0), 1))
                    let i = xs.indices.min { abs(xs[$0] - fx) < abs(xs[$1] - fx) } ?? 0
                    if i != touch { touch = i; UISelectionFeedbackGenerator().selectionChanged() }
                }
                .onEnded { _ in touch = nil })
        }
    }
}

/// Маленький график для карточки на главной.
struct OverviewSparkline: View {
    let series: [BPoint]
    var body: some View {
        let ys = series.map(\.value)
        let (mn, mx) = chartRange(ys)
        OverviewLine(xs: normalizedX(series), ys: ys, mn: mn, mx: mx)
            .stroke(Color.white, style: StrokeStyle(lineWidth: 1.6, lineCap: .round, lineJoin: .round))
            .accessibilityHidden(true)
    }
}

// MARK: - Экран

struct SandboxPortfolioView: View {
    @EnvironmentObject var s: AppStore
    var initialTab = "Детали"
    var body: some View {
        PortfolioContents(initialTab: initialTab).id("\(s.sessionGeneration)|\(s.tradingGeneration)|\(s.beSelected ?? "")")
    }
}

private struct PortfolioContents: View {
    @EnvironmentObject var s: AppStore
    @State private var period: OverviewPeriod = .month
    @State private var shown: BOverview? = nil
    @State private var shownPeriod: OverviewPeriod = .month
    @State private var loading = false
    @State private var error: String? = nil
    @State private var touch: Int? = nil
    @State private var reload = 0
    /// Компания, по доле которой открыто пояснение о лимите.
    @State private var limitInfo: LimitInfo? = nil
    @State private var tab: String
    private let tabs = ["Детали", "Чат", "Мониторинг", "Налоги", "Цели", "Операции"]

    init(initialTab: String) {
        _tab = State(initialValue: initialTab)
    }

    private var accountName: String {
        s.beAccounts.first { $0.id == s.beSelected }?.name ?? "T-Bonds"
    }

    var body: some View {
        VStack(spacing: 0) {
            PortfolioHeader(title: "Мой портфель", tabs: tabs, tab: $tab,
                            badge: s.feedPending.isEmpty ? nil : "Мониторинг") { s.openRulesEdit() }
                .background(Color.black).zIndex(1)
            switch tab {
            case "Цели": GoalsView()
            case "Налоги": TaxView()
            case "Чат": ChatView(embedded: true).clipped()
            case "Мониторинг": MonitoringView()
            case "Операции": OperationsScreen(embedded: true)
            default: details
            }
        }
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
        .sheet(item: $limitInfo) { info in
            LimitSheet(info: info) { limitInfo = nil; s.openRulesEdit() }
                .fittedSheet().presentationBackground(T.card).presentationDragIndicator(.visible)
        }
        .onAppear {
            if let t = s.portfolioTab { tab = t; s.portfolioTab = nil }
            if shown == nil, let o = s.beOverview, o.account_id.isEmpty || o.account_id == s.beSelected {
                if period == .month { shown = o; shownPeriod = .month }
            }
        }
        // Налоги запрашиваем заранее, пока клиент смотрит портфель: вкладка открывается без ожидания.
        .task(id: "\(s.beSelected ?? "")|\(s.overviewGeneration)") { async let yield: Void = s.loadPortfolioYield(); _ = try? await s.loadTaxes(); await yield }
        .onChange(of: s.portfolioTab) { _, t in if let t { tab = t; s.portfolioTab = nil } }
        .task(id: "\(s.beSelected ?? "")|\(period.rawValue)|\(reload)|\(s.overviewGeneration)") { await load(force: false) }
        .onChange(of: s.beOverview) { _, o in
            guard let o, o.account_id.isEmpty || o.account_id == s.beSelected else { return }
            if period == .month { shown = o; shownPeriod = .month }
        }
    }

    private var details: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                if let o = shown {
                    header(o)
                    chart(o)
                    if let d = s.decl, d.kind != nil {
                        // Показатели считаются по бумагам счёта тем же способом, что и при сборке портфеля.
                        PortfolioAbout(decl: d, positions: o.positions,
                                       yield: s.beSelected.flatMap { s.portfolioYields[$0]?.yield_pct }) { s.openRulesEdit() }
                    }
                    if o.positions.isEmpty {
                        assetBreakdown(o)
                        empty
                    } else {
                        // Аналитика структуры и список облигаций — одна карточка: плашка группы фильтрует список.
                        PortfolioStructureCard(o: o) { g in
                            guard let limit = o.issuer_limit_pct else { return }
                            limitInfo = LimitInfo(name: g.title, value: g.value, share: g.share, limit: limit,
                                                  total: o.bonds_value + o.cash)
                        }
                    }
                    questions
                } else if s.beOverviewUnsupported {
                    Note(text: "Обзор счёта недоступен — обновите сервер",
                         icon: "exclamationmark.triangle.fill", color: T.orange)
                } else if let e = error {
                    Card(spacing: 12) {
                        Text("Не удалось загрузить портфель").font(F.h3)
                        Text(e).font(F.sm).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
                        SecondaryButton("Повторить") { reload += 1 }
                    }
                } else if s.beSelected == nil {
                    Note(text: "Сначала откройте счёт в настройках.", icon: "exclamationmark.triangle.fill", color: T.orange)
                } else {
                    ProgressView().tint(.white).frame(maxWidth: .infinity).padding(.top, 120)
                }
            }
            .padding(.horizontal, 16).padding(.bottom, 24)
        }
        .scrollIndicators(.hidden)
        .refreshable {
            if period == .month {
                do {
                    try await s.beRefresh()
                    if s.beOverviewFailed { error = "Не удалось обновить обзор счёта" }
                } catch {
                    if !Task.isCancelled { self.error = error.localizedDescription }
                }
            } else {
                await load(force: true)
            }
        }
        .safeAreaInset(edge: .bottom) {
            // Свободные деньги агент вкладывает по профилю: сначала соберёт портфель, купит после подтверждения.
            if let o = shown, o.cash >= 1000, s.decl?.kind != nil {
                FloatDock { PrimaryButton("Вложить свободные \(rub(o.cash.rounded(.down)))") { s.startPortfolioSetup() } }
            }
        }
    }

    /// Частые вопросы о портфеле: ответ даёт агент в чате по данным счёта.
    private var questions: some View {
        QACard(title: "Вопросы о портфеле", about: "о портфеле", onAsk: { s.askOwnQuestion() }) {
            ask("Купоны", "Когда и сколько придёт", "Когда и сколько купонов придёт по моему портфелю?")
            ask("Налоги", "Сколько удержат с купонов", "Какой налог удержат с купонов по моему портфелю?")
            ask("Оферты и погашения", "Ближайшие даты", "Какие оферты и погашения ближайшие в моём портфеле?")
        }
    }
    private func ask(_ title: String, _ sub: String, _ question: String) -> some View {
        Button { s.chatDraft = question; s.openAgentChat() } label: { QARow(title: title, sub: sub) }.buttonStyle(.plain)
    }

    private func load(force: Bool) async {
        let p = period
        loading = shown == nil || shownPeriod != p; error = nil
        defer { if !Task.isCancelled, p == period { loading = false } }
        do {
            let o = try await s.beLoadOverview(p.rawValue, force: force)
            guard !Task.isCancelled, p == period else { return }
            if let o { shown = o; shownPeriod = p; touch = nil }
        } catch {
            guard !Task.isCancelled, p == period else { return }
            if shown == nil { self.error = error.localizedDescription }
            else {
                if shownPeriod != p { period = shownPeriod }
                s.showToast("Не удалось обновить: \(error.localizedDescription)")
            }
        }
    }

    // MARK: шапка

    private func header(_ o: BOverview) -> some View {
        let pts = o.series
        let idx = touch.flatMap { pts.indices.contains($0) ? $0 : nil }
        let value = idx.map { pts[$0].actual ?? pts[$0].value } ?? o.total
        let first = pts.first?.value ?? 0
        let change = idx.map { pts[$0].value - first } ?? o.change_period
        let changePct = idx != nil ? (first > 0 ? change / first * 100 : 0) : o.changePct
        let caption = idx.flatMap { pts[$0].date }.map { chartDate($0, intraday: shownPeriod.intraday) } ?? shownPeriod.caption
        return VStack(alignment: .leading, spacing: 6) {
            Text(accountName).font(.app(15)).foregroundStyle(T.muted).lineLimit(1)
            Text(rubT(value)).font(.app(34, .bold)).contentTransition(.numericText()).lineLimit(1).minimumScaleFactor(0.7)
            (Text(gainText(change, changePct)).foregroundColor(gainColor(change)) + Text("  \(caption)").foregroundColor(T.muted))
                .font(.app(16, .medium))
        }
        .padding(.top, 12)
        .accessibilityElement(children: .combine)
    }

    // MARK: график и периоды

    private func chart(_ o: BOverview) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Rectangle().fill(Color(hex: 0x1F1F21)).frame(height: 1)
            OverviewChart(series: o.series, loading: loading, touch: $touch)
                .frame(height: 260)
            Rectangle().fill(Color(hex: 0x1F1F21)).frame(height: 1)
            if let a = o.series.first?.date, let b = o.series.last?.date, o.series.count > 1 {
                HStack {
                    Text(chartDate(a, intraday: shownPeriod.intraday))
                    Spacer()
                    Text(chartDate(b, intraday: shownPeriod.intraday))
                }
                .font(.app(12)).foregroundStyle(T.muted)
                .padding(.horizontal, 16).padding(.top, 8)
            }
            HStack(spacing: 0) {
                ForEach(OverviewPeriod.allCases) { p in
                    Button {
                        guard p != period else { return }
                        withAnimation(.easeOut(duration: 0.2)) { touch = nil; period = p }
                    } label: {
                        Text(p.title).font(.app(14, .semibold)).lineLimit(1).minimumScaleFactor(0.75)
                            .foregroundStyle(period == p ? Color.black : Color.white)
                            .frame(maxWidth: .infinity, minHeight: 36)
                            .background(period == p ? Color.white : Color.clear)
                            .clipShape(Capsule())
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(period == p ? .isSelected : [])
                }
            }
            .padding(4).background(T.card).clipShape(Capsule())
            .padding(.horizontal, 16).padding(.top, 14)
        }
        .padding(.horizontal, -16)
    }

    // MARK: состав

    /// Старый сервер без долей эмитентов: облигации и рубли.
    private func assetBreakdown(_ o: BOverview) -> some View {
        let sum = max(o.bonds_value + o.cash, 0.01)
        let bondShare = max(o.bonds_value, 0) / sum
        return Card(spacing: 14) {
            GeometryReader { g in
                HStack(spacing: 3) {
                    if bondShare > 0 { Capsule().fill(T.blue).frame(width: max((g.size.width - 3) * bondShare, 6)) }
                    if bondShare < 1 { Capsule().fill(Color(hex: 0x8E8E93)) }
                }
            }
            .frame(height: 8)
            HStack(alignment: .top, spacing: 12) {
                part("Облигации", o.bonds_value, bondShare * 100, T.blue)
                part("Рубли", o.cash, (1 - bondShare) * 100, Color(hex: 0x8E8E93))
            }
        }
    }

    private func part(_ title: String, _ value: Double, _ share: Double, _ color: Color) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                Circle().fill(color).frame(width: 8, height: 8)
                Text(title).font(.app(15)).foregroundStyle(T.muted)
            }
            Text(rubT(value)).font(.app(17, .semibold)).lineLimit(1).minimumScaleFactor(0.8)
            Text("\(num(share, 1))%").font(.app(13)).foregroundStyle(T.muted)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
    }

    private var empty: some View {
        Card(spacing: 14) {
            Image(systemName: "doc.text.magnifyingglass").font(.system(size: 30, weight: .semibold)).foregroundStyle(T.muted)
            Text("В портфеле пока нет облигаций").font(F.h3)
            if s.decl?.kind != nil { PrimaryButton("Собрать портфель") { s.startPortfolioSetup() } }
            else { PrimaryButton("Определить профиль") { s.startOnboarding() } }
        }
    }
}

// MARK: - Доля выше лимита

/// Компания, доля которой выше лимита из профиля клиента.
struct LimitInfo: Identifiable {
    var id: String { name }
    let name: String
    let value: Double
    let share: Double
    let limit: Double
    let total: Double
    /// Сколько рублей сверх лимита.
    var excess: Double { max(value - total * limit / 100, 0) }
}

/// Пояснение о лимите на одну компанию и риске концентрации.
struct LimitSheet: View {
    let info: LimitInfo
    let editRules: () -> Void
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("\(info.name) — \(num(info.share, 1))% счёта").font(F.h2).fixedSize(horizontal: false, vertical: true).padding(.top, 34)
            Card(padding: 16, spacing: 0, bg: T.card2) {
                KVRow(label: "Лимит в вашем профиле", value: "до \(num(info.limit, 0))%")
                Divider2()
                KVRow(label: "Выше лимита на", value: rub(info.excess), valueColor: T.orange)
            }
            Text("Если у компании начнутся проблемы, пострадает большая часть счёта. Лимит на одну компанию ограничивает такой убыток.")
                .font(F.sm).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
            PrimaryButton("Понятно") { dismiss() }
            SecondaryButton("Изменить профиль") { editRules() }
        }
        .padding(.horizontal, 16).padding(.bottom, 12)
    }
}

