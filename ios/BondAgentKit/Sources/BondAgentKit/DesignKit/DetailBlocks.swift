import SwiftUI
import UIKit

// Блоки карточки инструмента: шапка с вкладками, плитки, шаги, расчёт дохода, строка облигации.

/// Шапка карточки: назад, название с подписью, избранное, поделиться и вкладки с подчёркиванием.
public struct DetailHeader: View {
    let title: String
    let subtitle: String
    var tint: Color = .black
    var favKey = ""
    let tabs: [String]
    @Binding var tab: String
    @EnvironmentObject var s: AppStore
    @Environment(\.dismiss) private var dismiss
    public init(title: String, subtitle: String, tint: Color = .black, favKey: String = "", tabs: [String], tab: Binding<String>) {
        self.title = title
        self.subtitle = subtitle
        self.tint = tint
        self.favKey = favKey
        self.tabs = tabs
        self._tab = tab
    }
    public var body: some View {
        VStack(spacing: 4) {
            ZStack {
                VStack(spacing: 1) {
                    Text(title).font(.app(17, .semibold)).lineLimit(1)
                    Text(subtitle).font(.app(13)).lineLimit(1)
                }
                .padding(.horizontal, 92)
                HStack(spacing: 0) {
                    Button { dismiss() } label: {
                        Image(systemName: "chevron.left").font(.system(size: 21, weight: .semibold)).frame(width: 44, height: 44, alignment: .leading)
                    }.accessibilityLabel("Назад")
                    Spacer()
                    Button { s.toggleFavorite(favKey) } label: {
                        Image(systemName: s.isFavorite(favKey) ? "star.fill" : "star").font(.system(size: 20, weight: .semibold)).frame(width: 42, height: 44)
                    }.accessibilityLabel("Избранное")
                    Button { s.showToast() } label: {
                        Image(systemName: "square.and.arrow.up").font(.system(size: 19, weight: .semibold)).frame(width: 36, height: 44, alignment: .trailing)
                    }.accessibilityLabel("Поделиться")
                }
            }
            .padding(.horizontal, 16)
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 26) {
                    ForEach(tabs, id: \.self) { t in
                        Button { withAnimation(.easeOut(duration: 0.15)) { tab = t } } label: {
                            VStack(spacing: 9) {
                                Text(t).font(.app(16)).opacity(tab == t ? 1 : 0.62)
                                Rectangle().fill(tab == t ? Color.white : Color.clear).frame(height: 2)
                            }
                            .fixedSize()
                        }
                    }
                }
                .padding(.horizontal, 16)
            }
        }
        .buttonStyle(.plain)
        .foregroundStyle(.white)
        .background(tint.ignoresSafeArea(edges: .top))
    }
}

/// Кнопка поверх содержимого у нижнего края, без подложки.
public struct FloatDock<Content: View>: View {
    @ViewBuilder var content: Content
    public init(@ViewBuilder content: () -> Content) {
        self.content = content()
    }
    public var body: some View {
        content.padding(.horizontal, 16).padding(.top, 34).padding(.bottom, 6)
            // Содержимое страницы уходит под кнопку в темноту, а не просвечивает вокруг неё.
            .background(LinearGradient(stops: [.init(color: .black.opacity(0), location: 0), .init(color: .black, location: 0.3)],
                                       startPoint: .top, endPoint: .bottom).ignoresSafeArea(edges: .bottom))
    }
}

/// Строка «назад» для экранов с крупным заголовком.
public struct BackBar<Trailing: View>: View {
    var title: String? = nil
    @ViewBuilder var trailing: Trailing
    public init(title: String? = nil, @ViewBuilder trailing: () -> Trailing) {
        self.title = title
        self.trailing = trailing()
    }
    @Environment(\.dismiss) private var dismiss
    public var body: some View {
        ZStack {
            if let title { Text(title).font(.app(17, .semibold)) }
            HStack {
                Button { dismiss() } label: {
                    Image(systemName: "chevron.left").font(.system(size: 21, weight: .semibold)).foregroundStyle(.white)
                        .frame(width: 44, height: 44, alignment: .leading)
                }.buttonStyle(.plain).accessibilityLabel("Назад")
                Spacer()
                trailing
            }
        }
        .frame(height: 44).padding(.horizontal, 16)
    }
}

extension BackBar where Trailing == EmptyView {
    public init(title: String? = nil) { self.init(title: title) { EmptyView() } }
}

/// Две плашки под графиком: значок, выделенное число и подпись.
public struct FactChips: View {
    let a: (String, String, String)
    let b: (String, String, String)
    public init(a: (String, String, String), b: (String, String, String)) {
        self.a = a
        self.b = b
    }
    public var body: some View {
        HStack(spacing: 12) { chip(a); chip(b) }
    }
    private func chip(_ c: (String, String, String)) -> some View {
        HStack(spacing: 8) {
            Image(systemName: c.0).font(.system(size: 14, weight: .semibold)).foregroundStyle(T.muted)
            (Text(c.1) + Text(" " + c.2).foregroundColor(T.muted)).font(.app(15, .medium)).lineLimit(1).minimumScaleFactor(0.8)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 16).frame(maxWidth: .infinity, minHeight: 44)
        .background(T.card).clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
    }
}

public struct NoteField: View {
    @Binding var text: String
    public init(text: Binding<String>) {
        self._text = text
    }
    public var body: some View {
        TextField("", text: $text, prompt: Text("Заметка для себя, чтобы не забыть").foregroundStyle(T.muted))
            .font(.app(17)).autocorrectionDisabled()
            .padding(.horizontal, 20).frame(height: 60)
            .background(T.card).clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
    }
}

public struct InfoTile: View {
    let title: String
    let sub: String
    var glow: Color? = nil
    public init(title: String, sub: String, glow: Color? = nil) {
        self.title = title
        self.sub = sub
        self.glow = glow
    }
    public var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(title).font(.app(18, .bold)).lineLimit(2).minimumScaleFactor(0.8)
            Spacer(minLength: 0)
            Text(sub).font(.app(14)).foregroundStyle(T.muted).lineLimit(2).fixedSize(horizontal: false, vertical: true)
        }
        .padding(18)
        .frame(maxWidth: .infinity, minHeight: 108, alignment: .topLeading)
        .background {
            ZStack {
                T.card
                if let glow { RadialGradient(colors: [glow.opacity(0.28), .clear], center: .topLeading, startRadius: 0, endRadius: 150) }
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
        .overlay { if glow != nil { RoundedRectangle(cornerRadius: 22, style: .continuous).stroke(Color.white.opacity(0.06), lineWidth: 1) } }
    }
}

/// Широкая кнопка-карточка: «Показать все».
public struct WideButton: View {
    let title: String
    let action: () -> Void
    public init(_ title: String, action: @escaping () -> Void) { self.title = title; self.action = action }
    public var body: some View {
        Button(action: action) {
            Text(title).font(.app(17)).foregroundStyle(T.blue)
                .frame(maxWidth: .infinity, minHeight: 56)
                .background(T.card).clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
        }.buttonStyle(PressStyle())
    }
}

/// Кнопка внутри карточки: «Посмотреть все», «Подробнее». Главная в паре — жёлтая.
public struct CardButton: View {
    let title: String
    var primary = false
    let action: () -> Void
    public init(_ title: String, primary: Bool = false, action: @escaping () -> Void) { self.title = title; self.primary = primary; self.action = action }
    public var body: some View {
        Button(action: action) {
            Text(title).font(.app(16)).foregroundStyle(primary ? T.ytext : T.blue)
                .frame(maxWidth: .infinity, minHeight: 48)
                .background(primary ? T.yellow : T.card2).clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        }.buttonStyle(PressStyle())
    }
}

/// Главный ответ блока: подпись, крупный ответ, строка под ним, знак справа и полоса долей с легендой.
/// Один вид у «Налогов» и «Мониторинга».
struct AnswerSection<Glyph: View>: View {
    struct Part {
        let label: String
        let value: String
        /// Доля на полосе.
        let weight: Double
        let color: Color
    }
    let title: String
    let answer: String
    let caption: String
    var parts: [Part] = []
    @ViewBuilder var glyph: Glyph

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .center, spacing: 12) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(title).font(.app(17)).foregroundStyle(T.muted).lineLimit(1).minimumScaleFactor(0.8)
                    Text(answer).font(.app(34, .bold)).lineLimit(1).minimumScaleFactor(0.7)
                    // Строка под ответом: то же начертание, только меньше.
                    Text(caption).font(.app(20, .semibold)).lineLimit(1).minimumScaleFactor(0.8).padding(.top, 2)
                }
                Spacer(minLength: 0)
                glyph
            }
            if !parts.isEmpty {
                GeometryReader { g in
                    let widths = ProposalSummary.segments(parts.map(\.weight), room: g.size.width)
                    HStack(spacing: ProposalSummary.gap) {
                        ForEach(Array(parts.enumerated()), id: \.offset) { i, p in Capsule().fill(p.color).frame(width: widths[i]) }
                    }
                }
                .frame(height: 8).accessibilityHidden(true)
                VStack(spacing: 8) {
                    ForEach(Array(parts.enumerated()), id: \.offset) { _, p in
                        HStack(spacing: 8) {
                            Circle().fill(p.color).frame(width: 8, height: 8)
                            Text(p.label).font(.app(15)).lineLimit(1)
                            Spacer(minLength: 8)
                            Text(p.value).font(.app(15, .semibold)).lineLimit(1)
                        }
                    }
                }
            }
        }
    }
}

/// Пронумерованные шаги с линией между кружками.
public struct StepsCard: View {
    let title: String
    let steps: [(String, String)]
    public init(title: String, steps: [(String, String)]) {
        self.title = title
        self.steps = steps
    }
    public var body: some View {
        Card(spacing: 0) {
            Text(title).font(F.h3).padding(.bottom, 18)
            ForEach(Array(steps.enumerated()), id: \.offset) { i, st in
                HStack(alignment: .top, spacing: 16) {
                    VStack(spacing: 0) {
                        Text("\(i + 1)").font(.app(15, .medium)).foregroundStyle(T.muted)
                            .frame(width: 40, height: 40).background(Circle().fill(T.card2))
                        if i < steps.count - 1 { Rectangle().fill(T.sep).frame(width: 1).frame(maxHeight: .infinity) }
                    }
                    VStack(alignment: .leading, spacing: 4) {
                        Text(st.0).font(.app(17)).fixedSize(horizontal: false, vertical: true)
                        Text(st.1).font(.app(14)).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(.top, 8).padding(.bottom, i < steps.count - 1 ? 22 : 0)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

/// Знак процента как в Т‑Банке: два круга и наклонная полоса с острыми кончиками и скруглёнными тупыми углами.
/// Геометрия снята с экрана операции «Проценты на остаток»; координаты — в долях стороны квадрата.
struct PercentGlyph: Shape {
    func path(in rect: CGRect) -> Path {
        let s = min(rect.width, rect.height)
        func pt(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: rect.minX + x * s, y: rect.minY + y * s) }
        var path = Path()
        for c in [pt(0.1826, 0.1844), pt(0.818, 0.818)] {
            path.addEllipse(in: CGRect(x: c.x - 0.183 * s, y: c.y - 0.183 * s, width: 0.366 * s, height: 0.366 * s))
        }
        // Полоса: нижний левый кончик, левый верхний угол, верхний правый кончик, правый нижний угол.
        let corners: [(CGPoint, CGFloat)] = [(pt(0.121, 0.942), 0.02), (pt(0.04, 0.738), 0.07),
                                             (pt(0.88, 0.064), 0.02), (pt(0.961, 0.269), 0.07)]
        let first = corners[0].0, last = corners[corners.count - 1].0
        path.move(to: CGPoint(x: (first.x + last.x) / 2, y: (first.y + last.y) / 2))
        for (i, corner) in corners.enumerated() {
            path.addArc(tangent1End: corner.0, tangent2End: corners[(i + 1) % corners.count].0, radius: corner.1 * s)
        }
        path.closeSubpath()
        return path
    }
}

struct IconRow: View {
    let icon: String
    let color: Color
    let title: String
    let sub: String
    var body: some View {
        HStack(spacing: 16) {
            Group {
                // Процент — свой знак, как в Т‑Банке; остальные иконки системные.
                if icon == "percent" { PercentGlyph().fill(.white).frame(width: 19, height: 19) }
                else { Image(systemName: icon).font(.system(size: 18, weight: .bold)).foregroundStyle(.white) }
            }
                .frame(width: 44, height: 44).background(Circle().fill(color))
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.app(17))
                Text(sub).font(.app(14)).foregroundStyle(T.muted)
            }
            Spacer(minLength: 0)
        }
    }
}

/// Блок вопросов: заголовок, строки с ответами и последней строкой — свой вопрос агенту.
struct QACard<Rows: View>: View {
    let title: String
    /// О чём клиент спросит агента: «о портфеле», «о налогах».
    let about: String
    let onAsk: () -> Void
    @ViewBuilder var rows: Rows
    var body: some View {
        Card(spacing: 4) {
            Text(title).font(F.h3).padding(.bottom, 6)
            rows
            Button(action: onAsk) { QARow(title: "Свой вопрос", sub: "Спросить агента \(about)") }.buttonStyle(.plain)
        }
    }
}

struct QARow: View {
    let title: String
    let sub: String
    var body: some View {
        HStack {
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(.app(17))
                Text(sub).font(.app(14)).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            Image(systemName: "chevron.right").font(.system(size: 14, weight: .semibold)).foregroundStyle(T.muted)
        }
        .padding(.vertical, 10).contentShape(Rectangle())
    }
}

/// Блок «Сколько можно заработать»: крупная сумма во вложенной карточке и синий ползунок.
public struct EarnCard<Extra: View>: View {
    let big: String
    let line1: String
    let line2: String
    let label: String
    @Binding var amount: Double
    let range: ClosedRange<Double>
    let step: Double
    @ViewBuilder var extra: Extra
    public init(big: String, line1: String, line2: String, label: String, amount: Binding<Double>, range: ClosedRange<Double>, step: Double, @ViewBuilder extra: () -> Extra) {
        self.big = big
        self.line1 = line1
        self.line2 = line2
        self.label = label
        self._amount = amount
        self.range = range
        self.step = step
        self.extra = extra()
    }
    public var body: some View {
        Card(spacing: 16) {
            Text("Сколько можно заработать").font(F.h3)
            VStack(spacing: 6) {
                Text(big).font(.app(30, .bold)).padding(.bottom, 6)
                Text(line1).font(.app(15))
                Text(line2).font(.app(15))
            }
            .frame(maxWidth: .infinity).padding(.vertical, 24)
            .background(T.card2).clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
            HStack { Text(label).font(.app(17)); Spacer(); Text(rub(amount)).font(.app(17)) }
            Slider(value: $amount, in: range, step: step).tint(T.blue)
            extra
        }
    }
}

/// Строка бумаги в списке: как в «Все облигации».
public struct BondListRow: View {
    @EnvironmentObject var s: AppStore
    let b: Bond
    public init(b: Bond) {
        self.b = b
    }
    public var body: some View {
        let m = s.market
        HStack(spacing: 14) {
            BondAva(b: b, size: 42)
            VStack(alignment: .leading, spacing: 4) {
                Text(b.name).font(.app(17, .medium)).lineLimit(1)
                HStack(spacing: 6) {
                    Text(termTxt(b)).foregroundStyle(T.muted)
                    Text(stars(b, m)).foregroundStyle(T.yellow)
                }.font(.app(14)).lineLimit(1)
            }
            Spacer(minLength: 8)
            VStack(alignment: .trailing, spacing: 4) {
                Text(pct(m.ytm(b), 2)).font(.app(17))
                Text("\(num(m.px(b), 2))% · \(rubT(m.px(b) * 10))").font(.app(14)).foregroundStyle(T.muted)
            }
        }
        .foregroundStyle(.white).contentShape(Rectangle())
    }
}

private let MNOM = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"]

public func matLong(_ b: Bond) -> String {
    let a = b.mat.split(separator: "-").map { Int($0) ?? 1 }
    return "\(MNOM[max(min(a[1], 12), 1) - 1]) \(a[0])"
}

public func termLong(_ b: Bond) -> String {
    let m = monthsTo(b.mat), y = m / 12, r = m % 12
    var parts: [String] = []
    if y > 0 { parts.append("\(y) \(plural(y, ["год", "года", "лет"]))") }
    if r > 0 { parts.append("\(r) \(plural(r, ["месяц", "месяца", "месяцев"]))") }
    return parts.joined(separator: " ")
}

// MARK: - Страница агента

/// Высота шторок. Шторка измеряет своё содержимое и берёт ближайшую высоту по сетке с шагом 30:
/// пустоты над кнопкой не остаётся, а шторки с близким объёмом текста открываются одинаково.
enum SheetSize {
    /// Шаг высоты измеренной шторки: над кнопкой остаётся меньше 10 pt сверх её отступа.
    /// Шаг 30 давал до 30 pt пустоты — заметно на короткой шторке с одним абзацем.
    static let step: CGFloat = 10
    /// Шаг для шторки подтверждения: её высота не измеряется, а считается по строкам, и запас нужен на перенос текста.
    static let estimatedStep: CGFloat = 30

    /// Обычный потолок шторки: выше содержимое прокручивается.
    static let limit: CGFloat = 660

    /// Самая низкая шторка: короткое сообщение с одной кнопкой. Ниже не опускаем, чтобы её было удобно смахнуть;
    /// прежний порог 240 оставлял над кнопкой короткой шторки до 60 pt пустоты.
    static let minimum: CGFloat = 180

    /// Ближайшая высота сетки, в которую помещается содержимое.
    static func fitting(_ content: CGFloat, limit: CGFloat = SheetSize.limit, step: CGFloat = SheetSize.step) -> CGFloat {
        min(max(((content - 0.5) / step).rounded(.up) * step, minimum), limit)
    }

    /// Потолок для шторки со списком сделок: почти весь экран, чтобы предложение из нескольких бумаг открывалось целиком.
    @MainActor static var tall: CGFloat { max(limit, UIScreen.main.bounds.height - 90) }

    /// Высота шторки подтверждения по числу строк карточки. Её не измеряем скрытой копией:
    /// у торговой шторки не должно быть второго экземпляра с кнопкой подтверждения.
    static func confirmation(rows: Int, extraLines: Int = 0, limit: CGFloat = SheetSize.limit) -> CGFloat {
        fitting(266 + 45 * CGFloat(max(rows, 1)) + 21 * CGFloat(extraLines), limit: limit, step: estimatedStep)
    }
}

private struct SheetMeasuringKey: EnvironmentKey { static let defaultValue = false }

extension EnvironmentValues {
    /// true у скрытой копии, по которой шторка измеряет высоту: копия не забирает фокус и ничего не запускает.
    var sheetMeasuring: Bool {
        get { self[SheetMeasuringKey.self] }
        set { self[SheetMeasuringKey.self] = newValue }
    }
}

/// Измеряет естественную высоту содержимого на скрытой копии (распорки в ней сжимаются до нуля)
/// и открывает шторку на ближайшей высоте сетки.
private struct FittedSheet: ViewModifier {
    /// false — высота точно по содержимому: для шторки с клавиатурой, где система сама добавляет отступ.
    var grid = true
    var limit = SheetSize.limit
    @State private var height: CGFloat = 330
    func body(content: Content) -> some View {
        content
            .background(alignment: .top) {
                content.environment(\.sheetMeasuring, true)
                    .fixedSize(horizontal: false, vertical: true)
                    .hidden().allowsHitTesting(false).accessibilityHidden(true)
                    .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { height = $0 }
            }
            .presentationDetents([.height(grid ? SheetSize.fitting(height, limit: limit) : height)])
    }
}

extension View {
    /// Шторка по высоте содержимого. Ставится на корень содержимого шторки.
    func fittedSheet(grid: Bool = true, limit: CGFloat = SheetSize.limit) -> some View { modifier(FittedSheet(grid: grid, limit: limit)) }
    /// Шторка подтверждения сделки по числу строк; `limit` — потолок для длинного списка сделок.
    func confirmationSheet(rows: Int, extraLines: Int = 0, limit: CGFloat = SheetSize.limit) -> some View {
        presentationDetents([.height(SheetSize.confirmation(rows: rows, extraLines: extraLines, limit: limit))])
    }
}
