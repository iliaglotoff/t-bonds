import SwiftUI

// График как на карточке бумаги в Т-Инвестициях: дневная «живая» линия без сглаживания,
// пунктир на уровне начала периода, периоды Д / Н / М / 6М / Г / Все и просмотр точки пальцем.
// Точки смоделированы детерминированно, линия одна и та же при каждом запуске:
// стратегия агента — помесячный бэктест, разложенный по торговым дням с рыночным шумом;
// облигации — путь цены к текущей котировке с волатильностью по дюрации.

struct ChartPoint { let date: Date; let v: Double; var alt: Double? = nil }

public enum ChartPeriod: String, CaseIterable, Identifiable {
    case d = "Д", w = "Н", m = "М", m6 = "6М", y = "Г", all = "Все"
    public var id: String { rawValue }
    var caption: String {
        switch self {
        case .d: return "за день"
        case .w: return "за неделю"
        case .m: return "за месяц"
        case .m6: return "за 6 месяцев"
        case .y: return "за год"
        case .all: return "за всё время"
        }
    }
    public var intraday: Bool { self == .d || self == .w }
}

public struct RNG {
    var s: UInt64
    mutating func next() -> Double { s = s &* 6364136223846793005 &+ 1442695040888963407; return Double(s >> 11) / Double(1 << 53) }
    public mutating func gauss() -> Double { let u = max(next(), 1e-12), v = next(); return sqrt(-2 * log(u)) * cos(2 * .pi * v) }
    public init(s: UInt64) {
        self.s = s
    }
}

/// Дневные закрытия и внутридневные точки одного инструмента.
public struct SeriesBank {
    let daily: [ChartPoint]
    let intraday: [ChartPoint]

    /// Внутри дня — броуновский мост между закрытиями: 10:00–18:50, шаг 10 минут, последние 5 дней.
    init(daily: [ChartPoint], seed: UInt64, vol: Double = 0.00055) {
        self.daily = daily
        var rng = RNG(s: seed)
        var out: [ChartPoint] = []
        let days = daily.suffix(6)
        for (prev, cur) in zip(days.dropLast(), days.dropFirst()) {
            let steps = 54
            var walk = [0.0]
            for _ in 0..<steps { walk.append(walk.last! + rng.gauss() * vol) }
            for k in 0...steps {
                let t = Double(k) / Double(steps)
                let bridge = walk[k] - t * walk[steps]
                let date = ChartModel.cal.date(bySettingHour: 10, minute: 0, second: 0, of: cur.date)!.addingTimeInterval(Double(k) * 600)
                let alt: Double? = (prev.alt != nil && cur.alt != nil) ? prev.alt! + (cur.alt! - prev.alt!) * t : nil
                out.append(ChartPoint(date: date, v: (prev.v + (cur.v - prev.v) * t) * (1 + bridge), alt: alt))
            }
        }
        intraday = out
    }

    func points(_ p: ChartPeriod) -> [ChartPoint] {
        switch p {
        case .d: return Array(intraday.suffix(55))
        case .w: return intraday
        case .m: return Array(daily.suffix(22))
        case .m6: return Array(daily.suffix(126))
        case .y: return Array(daily.suffix(252))
        case .all: return daily
        }
    }
}

public enum ChartModel {
    static let invested = 1_000_000.0
    static let cal: Calendar = { var c = Calendar(identifier: .gregorian); c.timeZone = TimeZone(identifier: "Europe/Moscow")!; return c }()

    /// Торговые дни: январь 2024 — декабрь 2025.
    static let days: [Date] = {
        var out: [Date] = []
        var day = cal.date(from: DateComponents(year: 2024, month: 1, day: 9))!
        let end = cal.date(from: DateComponents(year: 2025, month: 12, day: 30))!
        while day <= end {
            let wd = cal.component(.weekday, from: day)
            if wd != 1 && wd != 7 { out.append(day) }
            day = cal.date(byAdding: .day, value: 1, to: day)!
        }
        return out
    }()

    /// Стратегия агента: стоимость 1 000 000 ₽, вложенных в январе 2024. alt — те же деньги на вкладе.
    static let agent: SeriesBank = {
        let (a, d) = backtestSeries()
        var rng = RNG(s: 20_240_109)
        var noise = 0.0
        var raw: [(Date, Double, Double)] = []
        for day in days {
            let c = cal.dateComponents([.year, .month, .day], from: day)
            let dim = Double(cal.range(of: .day, in: .month, for: day)!.count)
            let f = Double((c.year! - 2024) * 12 + c.month! - 1) + Double(c.day! - 1) / dim
            let i = min(Int(f), a.count - 2), t = f - Double(i)
            // Шум возвращается к тренду, изредка бывают резкие движения — как вокруг заседаний ЦБ.
            var shock = rng.gauss() * 0.0019
            if rng.next() < 0.025 { shock += rng.gauss() * 0.009 }
            noise = noise * 0.86 + shock
            raw.append((day, (a[i] + (a[i + 1] - a[i]) * t) * (1 + noise), d[i] + (d[i + 1] - d[i]) * t))
        }
        let base = raw[0].1, baseD = raw[0].2
        return SeriesBank(daily: raw.map { ChartPoint(date: $0.0, v: $0.1 / base * invested, alt: $0.2 / baseD * invested) }, seed: 77_001)
    }()

    private static var bonds: [String: SeriesBank] = [:]

    /// Цена облигации в рублях: путь к текущей котировке, колебания тем сильнее, чем длиннее бумага.
    public static func bond(_ b: Bond, price: Double) -> SeriesBank {
        let key = "\(b.id)|\(price)"
        if let s = bonds[key] { return s }
        var seed: UInt64 = 1469598103934665603
        for u in b.id.utf8 { seed = (seed ^ UInt64(u)) &* 1099511628211 }
        var rng = RNG(s: seed)
        let end = price * 10
        let start = end * (1 + (rng.next() - 0.45) * 0.05 * max(b.dur, 0.6))
        let vol = 0.0008 + 0.0007 * b.dur
        var noise = 0.0
        var ns: [Double] = []
        for _ in days {
            var shock = rng.gauss() * vol
            if rng.next() < 0.02 { shock += rng.gauss() * vol * 5 }
            noise = noise * 0.93 + shock
            ns.append(noise)
        }
        let last = ns.last ?? 0, n = Double(max(days.count - 1, 1))
        let pts = days.enumerated().map { i, d -> ChartPoint in
            let t = Double(i) / n
            return ChartPoint(date: d, v: (start + (end - start) * t) * (1 + ns[i] - t * last))
        }
        let bank = SeriesBank(daily: pts, seed: seed ^ 0x9E3779B97F4A7C15, vol: vol * 0.25)
        bonds[key] = bank
        return bank
    }
}

struct LineShape: Shape {
    let v: [Double]; let mn: Double; let mx: Double
    func path(in r: CGRect) -> Path {
        var p = Path()
        let span = max(mx - mn, 1e-9)
        for (i, x) in v.enumerated() {
            let pt = CGPoint(x: r.width * CGFloat(i) / CGFloat(max(v.count - 1, 1)),
                             y: 12 + CGFloat((mx - x) / span) * (r.height - 24))
            if i == 0 { p.move(to: pt) } else { p.addLine(to: pt) }
        }
        return p
    }
}

/// Цена, график и периоды — верх карточки бумаги. Ставится в контейнер с отступами 16 и сам выходит до краёв.
public struct InstrumentChart: View {
    let bank: SeriesBank
    var showAlt = false
    var badge: String? = nil
    var legend: (String, String)? = nil
    /// Крупное число над графиком.
    let value: (Double) -> String
    /// Строка под числом: текущее значение, начало периода, период, дата под пальцем.
    let sub: (Double, Double, ChartPeriod, Date?) -> Text
    /// Пересчитать линии так, будто в начале периода вложено `normalize` ₽: стоимость, прирост и проценты считаются от одной суммы.
    var normalize: Double? = nil
    /// Подпись под графиком: период и дата его начала.
    var footer: ((ChartPeriod, Date) -> Text)? = nil

    @EnvironmentObject var s: AppStore
    @State private var period: ChartPeriod = .m6
    @State private var touch: Int? = nil
    @State private var tall = false

    public init(bank: SeriesBank, showAlt: Bool = false, badge: String? = nil, legend: (String, String)? = nil, value: @escaping (Double) -> String, sub: @escaping (Double, Double, ChartPeriod, Date?) -> Text,
                normalize: Double? = nil, footer: ((ChartPeriod, Date) -> Text)? = nil) {
        self.normalize = normalize
        self.footer = footer
        self.bank = bank
        self.showAlt = showAlt
        self.badge = badge
        self.legend = legend
        self.value = value
        self.sub = sub
    }
    public var body: some View {
        let pts = bank.points(period)
        let raw = pts.map(\.v)
        let k = normalize.map { $0 / max(raw.first ?? 1, 1e-9) } ?? 1
        let a = raw.map { $0 * k }
        let rawD = showAlt && !period.intraday ? pts.compactMap(\.alt) : []
        let kd = normalize.map { $0 / max(rawD.first ?? 1, 1e-9) } ?? 1
        let d = rawD.map { $0 * kd }
        let vals = a + d
        let mn = vals.min() ?? 0, mx = vals.max() ?? 1
        let first = a.first ?? 0
        let idx = touch.map { min(max($0, 0), a.count - 1) }
        let cur = idx.map { a[$0] } ?? (a.last ?? 0)

        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(value(cur)).font(.app(30, .bold))
                    sub(cur, first, period, idx.map { pts[$0].date }).font(.app(16, .medium))
                }
                Spacer(minLength: 8)
                VStack(alignment: .trailing, spacing: 10) {
                    if let badge {
                        Text(badge).font(.app(13, .medium)).foregroundStyle(T.greenSoft)
                            .padding(.horizontal, 8).padding(.vertical, 3)
                            .background(T.greenBg).clipShape(Capsule())
                    }
                    Button { s.showToast("Сообщим, когда доходность изменится") } label: {
                        Image(systemName: "bell.badge.fill").font(.system(size: 17, weight: .semibold)).foregroundStyle(.white)
                            .frame(width: 42, height: 42).background(Circle().fill(T.card2))
                    }.buttonStyle(.plain).accessibilityLabel("Уведомление о цене")
                }
            }
            .padding(.horizontal, 16).padding(.top, 26).padding(.bottom, 18)

            Rectangle().fill(Color(hex: 0x1F1F21)).frame(height: 1)
            GeometryReader { g in
                let w = g.size.width, h = g.size.height
                let span = max(mx - mn, 1e-9)
                let y0 = 12 + CGFloat((mx - first) / span) * (h - 24)
                ZStack(alignment: .topLeading) {
                    Path { p in p.move(to: CGPoint(x: 0, y: y0)); p.addLine(to: CGPoint(x: w, y: y0)) }
                        .stroke(Color(hex: 0x5A5A5E), style: StrokeStyle(lineWidth: 1, dash: [1.5, 3]))
                    if !d.isEmpty {
                        LineShape(v: d, mn: mn, mx: mx).stroke(T.blue.opacity(0.85), style: StrokeStyle(lineWidth: 1.5, lineJoin: .round))
                    }
                    LineShape(v: a, mn: mn, mx: mx).stroke(Color.white, style: StrokeStyle(lineWidth: 1.6, lineCap: .round, lineJoin: .round))
                    if let i = idx {
                        let x = w * CGFloat(i) / CGFloat(max(a.count - 1, 1))
                        let y = 12 + CGFloat((mx - a[i]) / span) * (h - 24)
                        Path { p in p.move(to: CGPoint(x: x, y: 0)); p.addLine(to: CGPoint(x: x, y: h)) }
                            .stroke(Color.white.opacity(0.35), lineWidth: 1)
                        Circle().fill(Color.white).frame(width: 9, height: 9).position(x: x, y: y)
                    }
                }
                .contentShape(Rectangle())
                .gesture(DragGesture(minimumDistance: 12)
                    .onChanged { v in
                        guard abs(v.translation.width) > abs(v.translation.height) || touch != nil else { return }
                        let i = Int((v.location.x / max(w, 1) * CGFloat(a.count - 1)).rounded())
                        if i != touch { touch = i; UISelectionFeedbackGenerator().selectionChanged() }
                    }
                    .onEnded { _ in touch = nil })
            }
            .frame(height: tall ? 460 : 336)
            Rectangle().fill(Color(hex: 0x1F1F21)).frame(height: 1)

            HStack(spacing: 10) {
                HStack(spacing: 0) {
                    ForEach(ChartPeriod.allCases) { p in
                        Button { withAnimation(.easeOut(duration: 0.2)) { period = p; touch = nil } } label: {
                            Text(p.rawValue).font(.app(15, .semibold))
                                .foregroundStyle(period == p ? Color.black : Color.white)
                                .frame(maxWidth: .infinity, minHeight: 36)
                                .background(period == p ? Color.white : Color.clear)
                                .clipShape(Capsule())
                        }.buttonStyle(.plain)
                    }
                }
                .padding(4).background(T.card).clipShape(Capsule())
                Button { withAnimation(.spring(response: 0.35, dampingFraction: 0.9)) { tall.toggle() } } label: {
                    Image(systemName: tall ? "arrow.down.right.and.arrow.up.left" : "arrow.up.left.and.arrow.down.right")
                        .font(.system(size: 14, weight: .bold)).foregroundStyle(.white)
                        .frame(width: 44, height: 44).background(Circle().fill(T.card))
                }.buttonStyle(.plain).accessibilityLabel(tall ? "Свернуть график" : "Развернуть график")
            }
            .padding(.horizontal, 16).padding(.top, 16)

            if let legend, !d.isEmpty {
                HStack(spacing: 14) {
                    dot(.white, legend.0); dot(T.blue, legend.1)
                    Spacer()
                }
                .padding(.horizontal, 16).padding(.top, 12)
            }
            if let footer, let start = pts.first?.date {
                footer(period, start).font(.app(13)).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, 16).padding(.top, 12)
            }
        }
        .padding(.horizontal, -16)
    }

    private func dot(_ c: Color, _ t: String) -> some View {
        HStack(spacing: 6) { Circle().fill(c).frame(width: 8, height: 8); Text(t).font(.app(13)).foregroundStyle(T.muted) }
    }
}

public func chartDate(_ d: Date, intraday: Bool) -> String {
    let f = DateFormatter()
    f.locale = Locale(identifier: "ru_RU")
    f.timeZone = TimeZone(identifier: "Europe/Moscow")
    f.dateFormat = intraday ? "d MMM, HH:mm" : "d MMM yyyy"
    return f.string(from: d)
}
