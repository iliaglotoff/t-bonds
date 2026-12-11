import SwiftUI

// Раздел «Облигации»: настоящие выпуски T‑Invest. «Выбор Т-Инвестиций» и «Все облигации» открывают карточку облигации.

/// «Выбор Т-Инвестиций» и «Все облигации». kind: "" — все, "gov" — ОФЗ, "corp" — компании.
public struct BondCatalogSections: View {
    @EnvironmentObject var s: AppStore
    let kind: String
    let byYield: Bool
    let query: String
    public init(kind: String, byYield: Bool, query: String = "") {
        self.kind = kind
        self.byYield = byYield
        self.query = query
    }

    public var body: some View {
        Group {
            if s.catalogScope == s.screenReadScope, let c = s.catalog {
                content(c)
            } else if s.catalogScope == s.screenReadScope, s.catalogFailed {
                Card(spacing: 12) {
                    Text("Не удалось загрузить облигации").font(F.body).foregroundStyle(T.muted)
                    CardButton("Повторить") { Task { await s.loadCatalog(force: true) } }
                }
                .padding(.top, 10)
            } else {
                ProgressView().tint(.white).frame(maxWidth: .infinity).padding(.vertical, 60)
            }
        }
        .task(id: s.screenReadScope) { await s.loadCatalog() }
    }

    @ViewBuilder private func content(_ c: BBondCatalog) -> some View {
        let searching = !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        let picks = kind == "gov" || searching ? [] : c.picks
        let bonds = sorted(c.bonds)
        if !picks.isEmpty {
            Text("Выбор Т-Инвестиций").font(F.h3).padding(.top, 10)
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(alignment: .top, spacing: 26) {
                    ForEach(picks) { b in
                        Button { s.openAsset(b.instrument_id) } label: {
                            VStack(spacing: 10) {
                                BondLogo(logo: b.logo, color: b.logo_color, name: b.name, size: 58)
                                Text(pct(b.yield_pct, 2)).font(.app(13)).foregroundStyle(.white)
                            }
                        }
                        .buttonStyle(PressStyle()).accessibilityLabel("\(b.name), \(pct(b.yield_pct, 2))")
                    }
                }
                .padding(.horizontal, 8)
            }
            .padding(.horizontal, -16).contentMargins(.horizontal, 16, for: .scrollContent)
        }
        Text(searching ? "Результаты поиска" : "Все облигации").font(F.h3).padding(.top, 10)
        if bonds.isEmpty {
            Text("Ничего не найдено. Попробуйте другое название или код выпуска.").font(F.body).foregroundStyle(T.muted)
        }
        LazyVStack(spacing: 0) {
            ForEach(bonds) { b in
                Button { s.openAsset(b.instrument_id) } label: { CatalogBondRow(b: b).padding(.vertical, 18) }
                    .buttonStyle(PressStyle())
            }
        }
    }

    private func sorted(_ all: [BCatalogBond]) -> [BCatalogBond] {
        let list = all.filter { kind == "gov" ? $0.gov : kind == "corp" ? !$0.gov : true }
        let terms = query.split(whereSeparator: \.isWhitespace).map(String.init)
        return list.filter { bond in
            let text = "\(bond.name) \(bond.issuer) \(bond.instrument_id)"
            return terms.allSatisfy { text.localizedCaseInsensitiveContains($0) }
        }.sorted { a, b in
            if byYield { return a.yield_pct > b.yield_pct }
            let ra = catalogRatingScore(a.rating), rb = catalogRatingScore(b.rating)
            return ra == rb ? a.yield_pct > b.yield_pct : ra > rb
        }
    }
}

/// Строка «Все облигации»: логотип, выпуск, срок со звёздами надёжности, доходность, цена.
struct CatalogBondRow: View {
    let b: BCatalogBond
    var body: some View {
        HStack(spacing: 14) {
            BondLogo(logo: b.logo, color: b.logo_color, name: b.name, size: 42)
            VStack(alignment: .leading, spacing: 4) {
                Text(b.name).font(.app(17, .medium)).lineLimit(1)
                HStack(spacing: 6) {
                    if let t = catalogTerm(b.maturity) { Text(t).foregroundStyle(T.muted) }
                    Text(String(repeating: "★", count: catalogStars(b.rating))).foregroundStyle(T.yellow)
                }
                .font(.app(14)).lineLimit(1)
            }
            Spacer(minLength: 8)
            VStack(alignment: .trailing, spacing: 4) {
                Text(pct(b.yield_pct, 2)).font(.app(17))
                Text("\(num(b.price_pct, 2))% · \(rubT(b.price_rub))").font(.app(14)).foregroundStyle(T.muted).lineLimit(1)
            }
        }
        .foregroundStyle(.white).contentShape(Rectangle())
    }
}

private let CATALOG_GRADES = ["AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-", "BB+", "BB", "BB-", "B+", "B", "B-"]

/// Чем выше рейтинг, тем больше число; без рейтинга — самое маленькое.
func catalogRatingScore(_ rating: String?) -> Int {
    guard let r = rating, let i = CATALOG_GRADES.firstIndex(of: r) else { return -1 }
    return CATALOG_GRADES.count - i
}

/// Звёзды надёжности как в Т-Инвестициях: AAA…AA- — три, A+…A- — две, ниже — одна.
func catalogStars(_ rating: String?) -> Int {
    guard let r = rating, let i = CATALOG_GRADES.firstIndex(of: r) else { return 1 }
    return i <= 3 ? 3 : i <= 6 ? 2 : 1
}

/// «2039-05-15» → «на 13 лет», меньше года — «на 7 мес».
func catalogTerm(_ maturity: String?, today: Date = Date()) -> String? {
    guard let m = maturity, let d = ISO8601DateFormatter.dateOnly.date(from: String(m.prefix(10))) else { return nil }
    let months = Calendar(identifier: .gregorian).dateComponents([.month], from: today, to: d).month ?? 0
    if months <= 0 { return nil }
    if months < 12 { return "на \(months) мес" }
    let y = months / 12
    return "на \(y) \(plural(y, ["год", "года", "лет"]))"
}

extension ISO8601DateFormatter {
    static let dateOnly: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withFullDate]
        return f
    }()
}
