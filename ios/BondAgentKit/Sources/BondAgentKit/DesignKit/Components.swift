import SwiftUI

extension Color {
    public init(hex: UInt32) {
        self.init(.sRGB, red: Double((hex >> 16) & 0xFF) / 255, green: Double((hex >> 8) & 0xFF) / 255, blue: Double(hex & 0xFF) / 255, opacity: 1)
    }
}

public enum T {
    static let bg = Color.black
    public static let card = Color(hex: 0x1C1C1E)
    public static let card2 = Color(hex: 0x2C2C2E)
    static let opt = Color(hex: 0x2E2E30)
    public static let sep = Color(hex: 0x38383A)
    public static let muted = Color(hex: 0x8E8E93)
    public static let yellow = Color(hex: 0xFFDD2D)
    static let ytext = Color(hex: 0x333333)
    static let ysoft = Color(hex: 0x3A3010)
    public static let blue = Color(hex: 0x428BF9)
    /// Рост и успех. Спокойнее системного зелёного, чтобы не спорить с жёлтым акцентом Т-Инвестиций.
    public static let green = Color(hex: 0x3DB66E)
    /// Тот же зелёный для подписей на тёмной зелёной подложке (метки, значки).
    public static let greenSoft = Color(hex: 0x62C68A)
    public static let greenBg = Color(hex: 0x15291D)
    public static let red = Color(hex: 0xF25A50)
    public static let orange = Color(hex: 0xFFB224)
    public static let tabbar = Color(hex: 0x1A1A1C)
}

public enum F {
    public static let large = Font.app(30, .bold)
    static let big = Font.app(42, .bold)
    public static let h2 = Font.app(24, .bold)
    public static let h3 = Font.app(20, .bold)
    public static let body = Font.app(17)
    static let bodyB = Font.app(17, .semibold)
    public static let sm = Font.app(15)
    public static let xs = Font.app(13)
    static let mono = Font.system(size: 12, design: .monospaced)
}

public func avaColor(_ s: String) -> Color {
    switch s {
    case "ОФЗ": return Color(hex: 0x1E7B3A)
    case "энергетика": return Color(hex: 0x2E5FA8)
    case "связь": return Color(hex: 0x7A2E8C)
    case "лизинг": return Color(hex: 0xB0452E)
    case "металлургия": return Color(hex: 0x4E5A66)
    case "АПК": return Color(hex: 0x5C7A1E)
    case "банки": return Color(hex: 0x1E6A7A)
    case "ритейл": return Color(hex: 0xA8336A)
    case "химия": return Color(hex: 0x8A6A1E)
    case "транспорт": return Color(hex: 0x3A4AA8)
    case "нефтегаз": return Color(hex: 0x7A4A2E)
    case "IT": return Color(hex: 0x1E7A66)
    default: return Color(hex: 0x555555)
    }
}
let BARS: [Color] = [Color(hex: 0x1E4A8C), Color(hex: 0x3D5E1F), Color(hex: 0x5A3A8C), Color(hex: 0x7A5A14), Color(hex: 0x6E2A3C), Color(hex: 0x1F5E5E), Color(hex: 0x4A4A50)]

public struct Card<Content: View>: View {
    var padding: CGFloat
    var spacing: CGFloat
    var bg: Color
    let content: Content
    public init(padding: CGFloat = 20, spacing: CGFloat = 12, bg: Color = T.card, @ViewBuilder content: () -> Content) {
        self.padding = padding; self.spacing = spacing; self.bg = bg; self.content = content()
    }
    public var body: some View {
        VStack(alignment: .leading, spacing: spacing) { content }
            .padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(bg)
            .clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
    }
}

public struct PrimaryButton: View {
    let title: String
    var disabled = false
    let action: () -> Void
    public init(_ title: String, disabled: Bool = false, action: @escaping () -> Void) { self.title = title; self.disabled = disabled; self.action = action }
    public var body: some View {
        Button(action: action) {
            Text(title).font(F.body).foregroundStyle(disabled ? T.muted : T.ytext)
                .frame(maxWidth: .infinity, minHeight: 56)
                .background(disabled ? Color(hex: 0x3A3A3C) : T.yellow)
                .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        }
        .buttonStyle(PressStyle())
        .disabled(disabled)
    }
}

struct SecondaryButton: View {
    let title: String
    var color: Color = T.blue
    let action: () -> Void
    init(_ title: String, color: Color = T.blue, action: @escaping () -> Void) { self.title = title; self.color = color; self.action = action }
    var body: some View {
        Button(action: action) {
            Text(title).font(F.body).foregroundStyle(color)
                .frame(maxWidth: .infinity, minHeight: 56)
                .background(T.card2)
                .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        }
        .buttonStyle(PressStyle())
    }
}

public struct PressStyle: ButtonStyle {
    public init() {
    }
    public func makeBody(configuration: Configuration) -> some View {
        configuration.label.opacity(configuration.isPressed ? 0.75 : 1).scaleEffect(configuration.isPressed ? 0.985 : 1)
            .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
    }
}

struct Dock<Content: View>: View {
    let content: Content
    init(@ViewBuilder content: () -> Content) { self.content = content() }
    var body: some View {
        VStack(spacing: 10) { content }
            // Снизу столько же, сколько у FloatDock: кнопки на всех экранах стоят на одной высоте.
            .padding(.horizontal, 16).padding(.top, 8).padding(.bottom, 6)
            .background(Color.black)
    }
}

struct ChipBar: View {
    let items: [(String, String)]
    let selected: String
    var equal = false
    let onSelect: (String) -> Void
    var body: some View {
        if equal {
            HStack(spacing: 8) { ForEach(items, id: \.0) { chip($0) } }
        } else {
            // Лента во всю ширину экрана (контейнер с отступами 16): чипы не обрезаются краем,
            // выбранный чип прокручивается в видимую часть.
            ScrollViewReader { proxy in
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 10) { ForEach(items, id: \.0) { chip($0).id($0.0) } }
                }
                .contentMargins(.horizontal, 16, for: .scrollContent)
                .padding(.horizontal, -16)
                .onAppear { proxy.scrollTo(selected, anchor: .center) }
                .onChange(of: selected) { _, v in withAnimation(.easeOut(duration: 0.25)) { proxy.scrollTo(v, anchor: .center) } }
            }
        }
    }
    private func chip(_ it: (String, String)) -> some View {
        let on = selected == it.0
        return Button { withAnimation(.easeOut(duration: 0.15)) { onSelect(it.0) } } label: {
            Text(it.1).font(.app(16, .medium)).lineLimit(1).minimumScaleFactor(equal ? 0.75 : 1).fixedSize(horizontal: !equal, vertical: false)
                .foregroundStyle(on ? Color.black : Color.white)
                .padding(.horizontal, equal ? 6 : 18)
                .frame(maxWidth: equal ? .infinity : nil, minHeight: 44)
                .background(on ? Color.white : T.card2)
                .clipShape(Capsule())
        }.buttonStyle(.plain)
    }
}

enum TagStyle { case neutral, red, green, blue, yellow, solidYellow }
struct TagView: View {
    let text: String
    var style: TagStyle = .neutral
    var small = false
    var body: some View {
        Text(text).font(.app(small ? 13 : 15)).lineLimit(1)
            .foregroundStyle(fg)
            .padding(.horizontal, small ? 10 : 12).padding(.vertical, small ? 4 : 6)
            .background(bg).clipShape(Capsule())
    }
    private var fg: Color {
        switch style {
        case .neutral: return .white
        case .red: return Color(hex: 0xFF7A70)
        case .green: return T.greenSoft
        case .blue: return Color(hex: 0x6FA6FF)
        case .yellow: return T.yellow
        case .solidYellow: return .black
        }
    }
    private var bg: Color {
        switch style {
        case .neutral: return T.card2
        case .red: return Color(hex: 0x3A1614)
        case .green: return T.greenBg
        case .blue: return Color(hex: 0x1F3256)
        case .yellow: return T.ysoft
        case .solidYellow: return T.yellow
        }
    }
}

struct Radio: View {
    let on: Bool
    var body: some View {
        ZStack {
            Circle().fill(on ? T.blue : Color.clear)
            Circle().strokeBorder(on ? T.blue : Color(hex: 0x6C6C70), lineWidth: 2)
            if on { Image(systemName: "checkmark").font(.system(size: 13, weight: .bold)).foregroundStyle(.white) }
        }.frame(width: 28, height: 28)
    }
}

struct OptionRow: View {
    let title: String
    var subtitle: String? = nil
    let selected: Bool
    var bg: Color = T.opt
    let action: () -> Void
    var body: some View {
        Button(action: action) {
            HStack(spacing: 14) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).font(F.body).foregroundStyle(.white).multilineTextAlignment(.leading)
                    if let s = subtitle { Text(s).font(F.sm).foregroundStyle(T.muted) }
                }
                Spacer(minLength: 8)
                Radio(on: selected)
            }
            .padding(.horizontal, 20).padding(.vertical, 18)
            .frame(maxWidth: .infinity)
            .background(bg)
            .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
            .contentShape(Rectangle())
        }.buttonStyle(PressStyle())
    }
}

struct QMark: View {
    var body: some View {
        Text("?").font(.app(15, .semibold)).foregroundStyle(Color(hex: 0x9A9AA0))
            .frame(width: 26, height: 26).background(Circle().fill(Color(hex: 0x3A3A3C)))
    }
}

public struct KVRow: View {
    let label: String
    let value: String
    var valueColor: Color = .white
    var bold = false
    var q = false
    var chevron = false
    public init(label: String, value: String, valueColor: Color = .white, bold: Bool = false, q: Bool = false, chevron: Bool = false) {
        self.label = label
        self.value = value
        self.valueColor = valueColor
        self.bold = bold
        self.q = q
        self.chevron = chevron
    }
    public var body: some View {
        HStack(spacing: 10) {
            HStack(spacing: 8) {
                Text(label).font(bold ? F.bodyB : F.body).foregroundStyle(.white)
                if q { QMark() }
            }
            Spacer(minLength: 12)
            Text(value).font(bold ? F.bodyB : F.body).foregroundStyle(valueColor).multilineTextAlignment(.trailing)
            if chevron { Image(systemName: "chevron.right").font(.system(size: 13, weight: .semibold)).foregroundStyle(T.muted) }
        }
        .padding(.vertical, 14)
        .contentShape(Rectangle())
    }
}

struct CheckRow: View {
    let c: Check
    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text(c.ok ? "✓" : "!").font(.app(16, .bold)).foregroundStyle(c.ok ? T.green : T.red).frame(width: 16)
            Text(c.text).font(.app(16)).foregroundStyle(c.ok ? Color.white : Color(hex: 0xFFC2BD))
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

struct SignAva: View {
    let sell: Bool
    var body: some View {
        Image(systemName: sell ? "minus" : "plus").font(.system(size: 18, weight: .bold))
            .foregroundStyle(sell ? Color(hex: 0xFF7A70) : T.greenSoft)
            .frame(width: 48, height: 48).background(Circle().fill(sell ? Color(hex: 0x3A1614) : T.greenBg))
    }
}

struct BondRow: View {
    @EnvironmentObject var s: AppStore
    let h: Holding
    let val: Double
    var body: some View {
        let b = B(h.id), m = s.market
        let bad = s.decl.map { rIdx(m.rat(b)) > rIdx($0.min_rating) } ?? false
        HStack(spacing: 14) {
            BondAva(b: b)
            VStack(alignment: .leading, spacing: 3) {
                Text(b.name).font(F.body).foregroundStyle(.white).lineLimit(1).truncationMode(.tail)
                HStack(spacing: 6) {
                    Text(termTxt(b)).foregroundStyle(T.muted)
                    Text(bad ? m.rat(b) : stars(b, m)).foregroundStyle(bad ? T.red : T.yellow)
                }.font(F.sm).lineLimit(1)
            }
            Spacer(minLength: 8)
            VStack(alignment: .trailing, spacing: 3) {
                Text(pct(m.ytm(b), 2)).font(F.body).foregroundStyle(.white)
                Text("\(h.qty) шт. · \(pct(Double(h.qty) * m.cost(b) / val * 100))").font(F.sm).foregroundStyle(T.muted)
            }
        }
        .padding(.vertical, 6)
        .contentShape(Rectangle())
    }
}

struct Tile2: View {
    let title: Text
    let subtitle: String
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            title.font(.app(26, .bold)).lineLimit(2).minimumScaleFactor(0.7)
            Spacer(minLength: 0)
            Text(subtitle).font(.app(16)).foregroundStyle(T.muted)
        }
        .padding(20)
        .frame(maxWidth: .infinity, minHeight: 150, alignment: .topLeading)
        .background(T.card)
        .clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
    }
}

public struct CompBars: View {
    @EnvironmentObject var s: AppStore
    let hold: [Holding]
    let mode: String
    public init(hold: [Holding], mode: String) {
        self.hold = hold
        self.mode = mode
    }
    public var body: some View {
        let m = s.market
        var g: [String: Double] = [:]
        for h in hold {
            let b = B(h.id)
            let k = mode == "a" ? (b.gov ? "ОФЗ" : "Корпоративные") : mode == "s" ? capFirst(b.sector) : b.issuer
            g[k, default: 0] += Double(h.qty) * m.cost(b)
        }
        let tot = max(g.values.reduce(0, +), 1)
        let rows = Array(g.sorted { $0.value > $1.value }.prefix(mode == "c" ? 6 : 8))
        let mx = rows.first?.value ?? 1
        return VStack(spacing: 10) {
            ForEach(Array(rows.enumerated()), id: \.offset) { i, row in
                HStack(spacing: 12) {
                    Text(row.key).font(.app(16)).lineLimit(1).minimumScaleFactor(0.7)
                        .frame(width: 128, alignment: .leading)
                    GeometryReader { geo in
                        let w = max(row.value / mx, 0.06) * geo.size.width
                        let label = pct(row.value / tot * 100, 2)
                        HStack(spacing: 0) {
                            Spacer(minLength: 0)
                            if w < 92 { Text(label).font(.app(15)).padding(.trailing, 8) }
                            ZStack(alignment: .trailing) {
                                RoundedRectangle(cornerRadius: 12, style: .continuous).fill(BARS[i % BARS.count])
                                if w >= 92 { Text(label).font(.app(15)).padding(.trailing, 10) }
                            }.frame(width: w)
                        }
                    }.frame(height: 44)
                }
            }
        }
    }
}

struct SeriesShape: Shape {
    let v: [Double]; let mn: Double; let mx: Double; var fill = false
    func path(in r: CGRect) -> Path {
        var p = Path()
        for (i, x) in v.enumerated() {
            let pt = CGPoint(x: r.width * CGFloat(i) / CGFloat(max(v.count - 1, 1)),
                             y: 10 + CGFloat((mx - x) / max(mx - mn, 0.0001)) * (r.height - 20))
            if i == 0 { p.move(to: pt) } else { p.addLine(to: pt) }
        }
        if fill { p.addLine(to: CGPoint(x: r.width, y: r.height)); p.addLine(to: CGPoint(x: 0, y: r.height)); p.closeSubpath() }
        return p
    }
}

struct Bubble: View {
    let me: Bool
    let text: String
    var body: some View {
        HStack {
            if me { Spacer(minLength: 56) }
            Text(text).font(F.body).foregroundStyle(.white)
                .padding(.horizontal, 15).padding(.vertical, 12)
                .background(me ? T.blue : T.card2)
                .clipShape(UnevenRoundedRectangle(topLeadingRadius: 20, bottomLeadingRadius: me ? 20 : 6, bottomTrailingRadius: me ? 6 : 20, topTrailingRadius: 20, style: .continuous))
                .fixedSize(horizontal: false, vertical: true)
            if !me { Spacer(minLength: 56) }
        }
    }
}

/// Агент думает: точки и то, чем он занят, в одном пузыре на уровне аватара.
/// Высота пузыря равна высоте аватара, поэтому при смене подписи ничего не сдвигается по вертикали.
struct TypingBubble: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    var status = "Анализирую запрос"
    /// Показывать подпись рядом с точками.
    var showsStatus = true
    var body: some View {
        HStack(spacing: 10) {
            TimelineView(.animation(minimumInterval: 1.0 / 30, paused: reduceMotion)) { timeline in
                let phase = timeline.date.timeIntervalSinceReferenceDate * 2 * .pi / 1.4
                HStack(spacing: 5) {
                    ForEach(0..<3) { i in
                        let wave = reduceMotion ? 0.6 : (1 + cos(phase - Double(i) * 0.9)) / 2
                        Circle()
                            .fill(LinearGradient(colors: [.white.opacity(0.35 + wave * 0.65), T.muted.opacity(0.25 + wave * 0.65)], startPoint: .topLeading, endPoint: .bottomTrailing))
                            .frame(width: 7, height: 7)
                            .offset(y: reduceMotion ? 0 : 1 - 2 * wave)
                    }
                }
            }
            if showsStatus {
                Text(status).font(.app(15)).foregroundStyle(T.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .layoutPriority(1)
                    .contentTransition(.opacity)
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 8).frame(minHeight: 36)
        .background(T.card2).clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
        .animation(.easeOut(duration: 0.2), value: status)
        .accessibilityElement(children: .ignore).accessibilityLabel(status)
    }
}

struct Composer: View {
    @Binding var text: String
    let placeholder: String
    var disabled = false
    let onSend: () -> Void
    var body: some View {
        HStack(spacing: 10) {
            TextField("", text: $text, prompt: Text(placeholder).foregroundStyle(T.muted))
                .font(F.body).foregroundStyle(.white)
                .padding(.horizontal, 16).frame(height: 46)
                .background(T.card).clipShape(Capsule())
                .autocorrectionDisabled()
                .submitLabel(.send).onSubmit(onSend)
                .disabled(disabled)
            Button(action: onSend) {
                Image(systemName: "arrow.up").font(.system(size: 18, weight: .bold)).foregroundStyle(.black)
                    .frame(width: 46, height: 46).background(Circle().fill(T.yellow))
            }.buttonStyle(PressStyle()).disabled(disabled)
        }
    }
}

struct ProgressLine: View {
    let value: Double
    var body: some View {
        GeometryReader { g in
            ZStack(alignment: .leading) {
                Capsule().fill(Color(hex: 0x3A3A3C))
                Capsule().fill(T.blue).frame(width: g.size.width * value)
            }
        }
        .frame(width: 160, height: 8)
        .animation(.easeOut(duration: 0.3), value: value)
    }
}

public struct Divider2: View {
    public init() {}
    public var body: some View { Rectangle().fill(T.sep).frame(height: 0.5) }
}

public struct JSONBlock: View {
    let text: String
    public init(text: String) {
        self.text = text
    }
    public var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            Text(text).font(F.mono).foregroundStyle(Color(hex: 0xD6E4FF)).textSelection(.enabled)
                .padding(12)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(hex: 0x0D0D0F))
        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
    }
}
