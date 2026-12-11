import SwiftUI

// Аналитика структуры портфеля: кольцо или столбики долей, срезы по эмитентам, отраслям и рейтингу,
// плашки групп. Плашка или сегмент выбирают группу — список облигаций ниже
// показывает только её.

/// По какому признаку делим счёт.
enum StructureCut: String, CaseIterable, Identifiable {
    case issuers, sectors, rating
    var id: String { rawValue }
    var title: String {
        switch self {
        case .issuers: return "Эмитенты"
        case .sectors: return "Отрасли"
        case .rating: return "Рейтинг"
        }
    }
    var caption: String {
        switch self {
        case .issuers: return "Счёт по эмитентам"
        case .sectors: return "Счёт по отраслям"
        case .rating: return "Счёт по кредитному рейтингу"
        }
    }
}

/// Значок группы в плашке.
enum StructureBadge: Equatable {
    case logo(logo: String?, color: String?, name: String)
    case symbol(String)
    case text(String)
}

/// Доля счёта: компания, отрасль, рейтинг, год погашения или свободные рубли.
struct StructureGroup: Identifiable, Equatable {
    let id: String
    let title: String
    let value: Double
    /// Доля в сумме среза, %.
    let share: Double
    let color: Color
    let badge: StructureBadge
    var positions: [BOverviewPosition] = []
    var isCash = false
    /// Доля компании выше лимита профиля.
    var overLimit = false
}

extension BOverviewPosition {
    /// Эмитент с сервера; у старого сервера — слова названия до номера выпуска.
    var issuerName: String {
        if let i = issuer, !i.isEmpty { return i }
        var words: [Substring] = []
        for w in title.split(separator: " ") {
            let up = w.uppercased()
            if w.contains(where: \.isNumber) || up.hasPrefix("БО") || up.hasPrefix("ПБО") { break }
            words.append(w)
        }
        return words.isEmpty ? title : words.joined(separator: " ")
    }
}

enum PortfolioStructure {
    /// Те же цвета, что у облигаций на экране покупки.
    static func color(_ index: Int) -> Color { ProposalSummary.color(index) }
    /// «Остальное» у Т‑Банка — светлый серо-голубой.
    static let restColor = Color(hex: 0xB3CDDB)
    static let cashColor = Color(hex: 0x48484A)
    /// Больше групп кольцо не читается: остальные сливаются в «Другие».
    static let maxGroups = 6
    static let noRating = "Без рейтинга"
    static let noSector = "Другие отрасли"
    static let gov = "ОФЗ"
    static let ratingOrder = ["AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-", "BB+", "BB", "BB-",
                              "B+", "B", "B-", "CCC", "CC", "C", "D"]

    static func symbol(sector: String) -> String {
        switch sector {
        case "Транспорт": return "tram.fill"
        case "Металлургия": return "hammer.fill"
        case "Нефть и газ": return "drop.fill"
        case "Банки": return "building.columns.fill"
        case "Девелопмент": return "building.2.fill"
        case "Телеком и IT": return "antenna.radiowaves.left.and.right"
        case "Ритейл": return "cart.fill"
        case "Лизинг": return "key.fill"
        case "Энергетика": return "bolt.fill"
        case "АПК": return "leaf.fill"
        case "Химия": return "flask.fill"
        case "Фармацевтика": return "pills.fill"
        case "Медицина": return "cross.case.fill"
        case "Государство": return "flag.fill"
        default: return "square.grid.2x2.fill"
        }
    }

    /// Группы среза. Доли — от облигаций и рублей вместе.
    static func groups(_ o: BOverview, cut: StructureCut) -> [StructureGroup] {
        func key(_ p: BOverviewPosition) -> String {
            switch cut {
            case .issuers: return p.issuerName
            case .sectors: return p.sector ?? noSector
            case .rating: return p.rating ?? (p.issuerName == gov ? gov : noRating)
            }
        }
        var order: [String] = [], buckets: [String: [BOverviewPosition]] = [:]
        for p in o.positions {
            let k = key(p)
            if buckets[k] == nil { order.append(k) }
            buckets[k, default: []].append(p)
        }
        func worth(_ k: String) -> Double { buckets[k]?.reduce(0) { $0 + $1.value } ?? 0 }
        switch cut {
        case .issuers:
            order.sort { worth($0) != worth($1) ? worth($0) > worth($1) : $0 < $1 }
        case .sectors:
            order.sort { ($0 == noSector) != ($1 == noSector) ? $1 == noSector : worth($0) != worth($1) ? worth($0) > worth($1) : $0 < $1 }
        case .rating:
            func rank(_ k: String) -> Int { k == gov ? -1 : ratingOrder.firstIndex(of: k) ?? 99 }
            order.sort { rank($0) < rank($1) }
        }
        let cash = max(o.cash, 0)
        let sum = max(order.reduce(0) { $0 + worth($1) } + cash, 0.01)
        let merges = (cut == .issuers || cut == .sectors) && order.count > maxGroups
        let shown = merges ? Array(order.prefix(maxGroups - 1)) : order
        var out: [StructureGroup] = shown.enumerated().map { i, k in
            let items = buckets[k] ?? []
            let badge: StructureBadge
            switch cut {
            case .issuers: badge = .logo(logo: items.first?.logo, color: items.first?.logo_color, name: items.first?.title ?? k)
            case .sectors: badge = .symbol(symbol(sector: k))
            case .rating: badge = k == noRating ? .text("?") : .text(k)
            }
            return StructureGroup(id: k, title: k, value: worth(k), share: worth(k) / sum * 100,
                                  color: color(i), badge: badge, positions: items,
                                  overLimit: cut == .issuers && o.issuers.first { $0.name == k }?.over_limit == true)
        }
        if merges {
            let rest = order.dropFirst(maxGroups - 1)
            let items = rest.flatMap { buckets[$0] ?? [] }
            let value = items.reduce(0) { $0 + $1.value }
            out.append(StructureGroup(id: "rest", title: "Другие · \(rest.count)", value: value, share: value / sum * 100,
                                      color: restColor, badge: .text("…"), positions: items))
        }
        if cash > 0 {
            out.append(StructureGroup(id: "cash", title: "Рубли", value: cash, share: cash / sum * 100,
                                      color: cashColor, badge: .text("₽"), isCash: true))
        }
        return out
    }
}

/// Значок группы: логотип эмитента, символ отрасли или подпись категории.
/// Подпись и символ — в стиле значка рейтинга с экрана формирования портфеля: белое на тёмно-сером.
struct StructureBadgeView: View {
    let badge: StructureBadge
    var size: CGFloat = 24
    static let fill = Color(hex: 0x3A3A3C)
    var body: some View {
        switch badge {
        case .logo(let logo, let color, let name):
            BondLogo(logo: logo, color: color, name: name, size: size)
        case .symbol(let name):
            Circle().fill(Self.fill).frame(width: size, height: size)
                .overlay { Image(systemName: name).font(.system(size: size * 0.44, weight: .semibold)).foregroundStyle(.white) }
        case .text(let t):
            Text(t).font(.app(size * 0.44, .bold)).foregroundStyle(.white).fixedSize()
                .padding(.horizontal, size * 0.27).frame(minWidth: size, minHeight: size)
                .background(Capsule().fill(Self.fill))
        }
    }
}

/// Кольцо долей: цветные сегменты и процент снаружи; значки групп — в плашках под кольцом.
/// Нажатие на сегмент выбирает группу.
struct StructureRing: View {
    let groups: [StructureGroup]
    @Binding var selection: String?
    var size: CGFloat = 250
    private let radius: CGFloat = 72
    private let line: CGFloat = 26

    private struct Arc: Identifiable {
        let id: String
        let group: StructureGroup
        /// Границы сегмента на окружности, доли круга от 0 до 1.
        let start: Double, end: Double
        var mid: Double { (start + end) / 2 }
    }

    /// Мелкая доля не уже круглой головы сегмента: её расширяем, остальные сжимаем пропорционально.
    private var arcs: [Arc] {
        let least = 0.03
        let raw = groups.map { max($0.share / 100, least) }
        let total = max(raw.reduce(0, +), 0.0001)
        var at = 0.0
        return zip(groups, raw).map { g, f in
            defer { at += f / total }
            return Arc(id: g.id, group: g, start: at, end: at + f / total)
        }
    }

    private func point(_ fraction: Double, _ r: CGFloat) -> CGSize {
        let angle = fraction * 2 * .pi - .pi / 2
        let horizontal: Double = cos(angle)
        let vertical: Double = sin(angle)
        return CGSize(width: r * CGFloat(horizontal), height: r * CGFloat(vertical))
    }

    var body: some View {
        let arcs = arcs
        ZStack {
            // Как на кольце трат в Т‑Банке: у сегмента круглая голова, она ложится на начало следующего.
            // Поэтому рисуем с конца: каждый следующий по часовой стрелке оказывается под предыдущим.
            ForEach(Array(arcs.enumerated()), id: \.element.id) { i, arc in
                let picked = selection == arc.id
                // Невыбранные сегменты гасим смешением с фоном карточки, а не прозрачностью:
                // иначе в местах, где головы сегментов лежат друг на друге, проступают тёмные пятна.
                let tint = selection == nil || picked ? arc.group.color : arc.group.color.mix(with: T.card, by: 0.7)
                Circle()
                    .trim(from: arc.start, to: arc.end)
                    .stroke(tint, style: StrokeStyle(lineWidth: picked ? line + 6 : line, lineCap: .round))
                    .frame(width: radius * 2, height: radius * 2)
                    .rotationEffect(.degrees(-90))
                    .zIndex(picked ? Double(arcs.count + 1) : Double(arcs.count - i))
            }
            ForEach(arcs) { arc in
                let dim = selection != nil && selection != arc.id
                Text("\(numT(arc.group.share, 1))%")
                    .font(.app(12)).foregroundStyle(arc.group.overLimit ? T.orange : T.muted)
                    .offset(point(arc.mid, radius + 38)).opacity(dim ? 0.4 : 1).zIndex(100)
            }
            if let g = groups.first(where: { $0.id == selection }) {
                VStack(spacing: 1) {
                    Text(g.title).font(.app(12)).foregroundStyle(T.muted).lineLimit(1).minimumScaleFactor(0.7)
                    Text(rubT(g.value.rounded())).font(.app(15, .semibold)).lineLimit(1).minimumScaleFactor(0.7)
                }
                .frame(width: (radius - line / 2) * 2 - 14).zIndex(100)
            }
        }
        .frame(width: size, height: size)
        .contentShape(Rectangle())
        .gesture(SpatialTapGesture().onEnded { tap in
            let dx = tap.location.x - size / 2, dy = tap.location.y - size / 2
            let distance = sqrt(dx * dx + dy * dy)
            guard distance > radius - line, distance < radius + line + 26 else { return pick(nil) }
            var fraction = (atan2(dy, dx) + .pi / 2) / (2 * .pi)
            if fraction < 0 { fraction += 1 }
            pick(arcs.first { fraction >= $0.start && fraction < $0.end }?.id)
        })
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(groups.map { "\($0.title) \(num($0.share, 0)) процентов" }.joined(separator: ", "))
    }

    private func pick(_ id: String?) {
        withAnimation(.easeInOut(duration: 0.2)) { selection = id == nil || selection == id ? nil : id }
    }
}

/// Те же группы столбиками.
struct StructureBars: View {
    let groups: [StructureGroup]
    @Binding var selection: String?
    var height: CGFloat = 250

    var body: some View {
        let top = max(groups.map(\.value).max() ?? 1, 1)
        let width = min(46, 300 / CGFloat(max(groups.count, 1)) - 10)
        HStack(alignment: .bottom, spacing: 10) {
            ForEach(groups) { g in
                VStack(spacing: 6) {
                    Text(rubT(g.value.rounded())).font(.app(11)).foregroundStyle(g.overLimit ? T.orange : T.muted)
                        .lineLimit(1).minimumScaleFactor(0.6)
                    RoundedRectangle(cornerRadius: 8, style: .continuous).fill(g.color)
                        .frame(width: width, height: max(8, g.value / top * 150))
                    Text(g.title).font(.app(11)).foregroundStyle(T.muted).lineLimit(2).multilineTextAlignment(.center)
                        .minimumScaleFactor(0.7).frame(height: 28, alignment: .top)
                }
                .frame(width: width + 14)
                .opacity(selection == nil || selection == g.id ? 1 : 0.3)
                .contentShape(Rectangle())
                .onTapGesture { withAnimation(.easeInOut(duration: 0.2)) { selection = selection == g.id ? nil : g.id } }
                .accessibilityElement(children: .ignore)
                .accessibilityLabel("\(g.title), \(rubT(g.value.rounded()))")
                .accessibilityAddTraits(.isButton)
            }
        }
        .frame(maxWidth: .infinity).frame(height: height)
    }
}

/// Элементы строками слева направо с переносом.
struct LeadingFlow: Layout {
    var spacing: CGFloat = 7

    private func rows(_ subviews: Subviews, width: CGFloat) -> [[(Int, CGSize)]] {
        var out: [[(Int, CGSize)]] = [[]]
        var x: CGFloat = 0
        for (i, v) in subviews.enumerated() {
            let sz = v.sizeThatFits(ProposedViewSize(width: width, height: nil))
            if x > 0 && x + sz.width > width { out.append([]); x = 0 }
            out[out.count - 1].append((i, sz))
            x += sz.width + spacing
        }
        return out
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let w = proposal.width ?? 360
        let r = rows(subviews, width: w)
        let h = r.reduce(CGFloat(0)) { $0 + ($1.map { $0.1.height }.max() ?? 0) } + spacing * CGFloat(max(r.count - 1, 0))
        return CGSize(width: w, height: h)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var y = bounds.minY
        for row in rows(subviews, width: bounds.width) {
            var x = bounds.minX
            for (i, sz) in row {
                subviews[i].place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(width: sz.width, height: sz.height))
                x += sz.width + spacing
            }
            y += (row.map { $0.1.height }.max() ?? 0) + spacing
        }
    }
}

/// Карточка «Структура портфеля» на экране портфеля: аналитика и список облигаций под ней.
struct PortfolioStructureCard: View {
    @EnvironmentObject var s: AppStore
    let o: BOverview
    /// Клиент спросил про долю выше лимита.
    var onLimit: (StructureGroup) -> Void

    @State private var cut: StructureCut = .issuers
    @State private var bars = false
    @State private var selection: String? = nil
    @State private var showAll = false

    var body: some View {
        let groups = PortfolioStructure.groups(o, cut: cut)
        let picked = groups.first { $0.id == selection }
        Card(spacing: 0) {
            Text("Структура портфеля").font(F.h3).frame(maxWidth: .infinity, alignment: .leading)
            HStack(spacing: 10) {
                Text(rubT((o.bonds_value + o.cash).rounded())).font(.app(28, .bold)).lineLimit(1).minimumScaleFactor(0.7)
                Text("\(rubT(o.bonds_value.rounded())) в облигациях").font(.app(12)).foregroundStyle(Color(hex: 0xAEAEB2))
                    .lineLimit(1).padding(.horizontal, 8).frame(height: 22).background(T.card2)
                    .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                Spacer(minLength: 0)
            }
            .padding(.top, 10)
            Text(cut.caption).font(.app(13)).foregroundStyle(T.muted).padding(.top, 2)

            Group {
                if bars { StructureBars(groups: groups, selection: $selection) }
                else { StructureRing(groups: groups, selection: $selection).frame(maxWidth: .infinity) }
            }
            .padding(.vertical, 4)

            HStack(spacing: 8) {
                HStack(spacing: 0) {
                    ForEach(StructureCut.allCases) { c in
                        Button {
                            guard c != cut else { return }
                            withAnimation(.easeInOut(duration: 0.2)) { cut = c; selection = nil }
                        } label: {
                            Text(c.title).font(.app(12.5)).lineLimit(1).minimumScaleFactor(0.75)
                                .frame(maxWidth: .infinity).frame(height: 32)
                                .background(cut == c ? Color(hex: 0x48484A) : .clear)
                                .clipShape(RoundedRectangle(cornerRadius: 11, style: .continuous))
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityAddTraits(cut == c ? .isSelected : [])
                    }
                }
                .padding(3).background(T.card2).clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                HStack(spacing: 0) {
                    mode("circle.dashed", "Кольцо", on: !bars) { bars = false }
                    mode("chart.bar.fill", "Столбики", on: bars) { bars = true }
                }
                .padding(3).background(T.card2).clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            }

            LeadingFlow(spacing: 7) {
                ForEach(groups) { g in
                    Button {
                        withAnimation(.easeInOut(duration: 0.2)) { selection = selection == g.id ? nil : g.id }
                    } label: {
                        HStack(spacing: 7) {
                            // Без обводки: цвет группы несёт сама плашка. У рублей — тот же флаг, что в строке «Рубль» портфеля.
                            if g.isCash { OperationIcon(kind: "money_in", size: 26) }
                            else { StructureBadgeView(badge: g.badge, size: 26) }
                            // Значок уже несёт название категории («AA») — второй раз его не пишем.
                            if g.badge != .text(g.title) { Text(g.title).font(.app(13)).lineLimit(1) }
                            Text(rubT(g.value.rounded())).font(.app(13)).foregroundStyle(Color(hex: 0xAEAEB2)).lineLimit(1)
                        }
                        .padding(.leading, 4).padding(.trailing, 11).frame(height: 34)
                        // Как плашки категорий в Т‑Банке: фон — тёмный оттенок цвета группы.
                        .background(g.isCash ? (selection == g.id ? Color(hex: 0x3A3A3C) : T.card2)
                                    : g.color.mix(with: T.card, by: selection == g.id ? 0.68 : 0.82))
                        .clipShape(Capsule())
                        .overlay { Capsule().strokeBorder(selection == g.id ? g.color : .clear, lineWidth: 1) }
                    }
                    .buttonStyle(PressStyle())
                    .accessibilityLabel("\(g.title), \(rubT(g.value.rounded()))")
                    .accessibilityAddTraits(selection == g.id ? .isSelected : [])
                }
            }
            .padding(.top, 14)

            list(picked).padding(.top, 22)
        }
        .foregroundStyle(.white)
        .onChange(of: groups.map(\.id)) { _, ids in
            // Данные обновились, и выбранной группы больше нет — показываем всё.
            if let sel = selection, !ids.contains(sel) { selection = nil }
        }
    }

    private func mode(_ symbol: String, _ label: String, on: Bool, _ run: @escaping () -> Void) -> some View {
        Button { withAnimation(.easeInOut(duration: 0.2)) { run() } } label: {
            Image(systemName: symbol).font(.system(size: 14, weight: .semibold))
                .frame(width: 36, height: 32)
                .background(on ? Color(hex: 0x48484A) : .clear)
                .clipShape(RoundedRectangle(cornerRadius: 11, style: .continuous))
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain).accessibilityLabel(label).accessibilityAddTraits(on ? .isSelected : [])
    }

    /// Облигации под аналитикой: все (три и «Показать все») или только выбранной группы.
    @ViewBuilder private func list(_ picked: StructureGroup?) -> some View {
        if let g = picked, g.isCash {
            VStack(alignment: .leading, spacing: 12) {
                Text("Рубли").font(F.h3)
                Text("Свободные рубли не приносят дохода. Агент подберёт облигации по вашему профилю и купит их только после подтверждения.")
                    .font(.app(14)).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
                if o.cash >= 1000, s.decl?.kind != nil {
                    PrimaryButton("Вложить свободные \(rub(o.cash.rounded(.down)))") { s.startPortfolioSetup() }
                }
            }
        } else {
            let all = o.positionsByName
            let rows = picked.map { g in g.positions.sorted { $0.title.localizedCaseInsensitiveCompare($1.title) == .orderedAscending } } ?? all
            let folded = picked == nil && all.count > 3 && !showAll
            VStack(alignment: .leading, spacing: 0) {
                HStack {
                    Text(picked?.title ?? "Облигации").font(F.h3).lineLimit(1)
                    Spacer(minLength: 8)
                    if picked != nil {
                        Button("Все облигации") { withAnimation(.easeInOut(duration: 0.2)) { selection = nil } }
                            .font(.app(14)).foregroundStyle(Color(hex: 0x689EF5))
                    }
                }
                if let g = picked {
                    // Под названием группы — её доля простой подписью. Доля выше лимита профиля оранжевая,
                    // рядом лимит; по нажатию объясняем лимит и риск.
                    let share = "\(numT(g.share, 1))% счёта"
                    if g.overLimit, let limit = o.issuer_limit_pct {
                        Button { onLimit(g) } label: {
                            (Text(share).foregroundStyle(T.orange) + Text(" · лимит \(numT(limit, 1))%").foregroundStyle(T.muted))
                                .font(.app(14)).padding(.top, 3).contentShape(Rectangle())
                        }
                        .buttonStyle(PressStyle())
                        .accessibilityLabel("\(share), выше лимита \(numT(limit, 1)) процентов")
                        .accessibilityHint("Открывает пояснение о лимите")
                    } else {
                        Text(share).font(.app(14)).foregroundStyle(T.muted).padding(.top, 3)
                    }
                }
                VStack(spacing: 40) {
                    ForEach(folded ? Array(rows.prefix(3)) : rows) { p in
                        Button { s.openAsset(p.instrumentId) } label: { AccountPositionRow(p: p).contentShape(Rectangle()) }
                            .buttonStyle(PressStyle())
                    }
                    if picked == nil, all.count > 3 {
                        ShowAllButton(expanded: showAll) { withAnimation(.easeInOut(duration: 0.25)) { showAll.toggle() } }
                            .padding(.top, -11.4)
                    }
                }
                .padding(.top, 26)
            }
        }
    }
}
