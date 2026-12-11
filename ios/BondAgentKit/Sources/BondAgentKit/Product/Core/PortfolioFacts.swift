import Foundation

// Показатели набора облигаций. Правила и подписи одни и те же при сборке портфеля и в портфеле на счёте:
// в «О портфеле» клиент видит те же строки, что видел перед покупкой, посчитанные тем же способом.

enum PortfolioFacts {
    /// Бумага набора: только то, из чего считаются показатели.
    struct Paper: Equatable {
        var rating: String? = nil
        var isOFZ = false
        /// Дата погашения «ГГГГ-ММ-ДД».
        var maturity: String? = nil
    }

    struct Row: Identifiable, Equatable {
        let label: String
        let value: String
        /// Значение вышло за рамку профиля: на экране оно оранжевое.
        var outside = false
        var id: String { label }
    }

    /// ОФЗ узнаём по названию или биржевому коду: кредитного рейтинга у них нет.
    static func isOFZ(name: String?, code: String?, issuer: String? = nil) -> Bool {
        (issuer ?? "").uppercased() == "ОФЗ" || (name ?? "").uppercased().hasPrefix("ОФЗ") || (code ?? "").uppercased().hasPrefix("SU")
    }

    /// Доходность, число облигаций, рейтинг и погашение — по порядку.
    /// Рейтинг — низший среди корпоративных бумаг, погашение — самое позднее.
    /// `held` — выпуски, которые уже есть на счёте помимо этих бумаг: при докупке они входят в минимум профиля.
    static func rows(papers: [Paper], yield: Double?, decl: Decl?, held: Int = 0, today: Date = Date()) -> [Row] {
        var rows: [Row] = []
        if let yield { rows.append(Row(label: "Доходность к погашению", value: pct(yield))) }
        rows.append(Row(label: "Облигаций", value: "\(papers.count)", outside: decl.map { papers.count + max(0, held) < $0.min_issues } ?? false))

        let corporate = papers.filter { !$0.isOFZ }
        if !papers.isEmpty, corporate.isEmpty {
            rows.append(Row(label: "Рейтинг", value: "ОФЗ"))
        } else {
            let grades = corporate.compactMap { ratingGrade($0.rating) }
            if let lowest = grades.min(by: { catalogRatingScore($0) < catalogRatingScore($1) }) {
                let below = decl.map { catalogRatingScore(lowest) < catalogRatingScore($0.min_rating) } ?? false
                if grades.count == corporate.count || below { rows.append(Row(label: "Рейтинг", value: "от \(lowest)", outside: below)) }
            }
        }

        let dates = papers.compactMap { paper in paper.maturity.flatMap { ISO8601DateFormatter.dateOnly.date(from: String($0.prefix(10))) } }
        if let last = dates.max() {
            let horizon = decl.flatMap { Calendar.current.date(byAdding: .month, value: $0.horizon_months, to: today) }
            let late = horizon.map { last > $0.addingTimeInterval(3 * 86_400) } ?? false
            if dates.count == papers.count || late { rows.append(Row(label: "Погашение", value: "до \(ruDate(last, "dd.MM.yyyy"))", outside: late)) }
        }
        return rows
    }
}

extension BOverviewPosition {
    /// Облигация счёта как бумага набора.
    var fact: PortfolioFacts.Paper {
        PortfolioFacts.Paper(rating: rating, isOFZ: PortfolioFacts.isOFZ(name: name, code: ticker, issuer: issuer), maturity: maturity)
    }
}
