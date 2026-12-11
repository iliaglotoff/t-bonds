import Foundation

/// Конструктор на экране сборки портфеля без вёрстки: бегунки срока размещения денег и доходности.
/// Оба выбора действуют на одну сборку и остаются в рамке профиля: срок только короче горизонта,
/// доходность меняет долю ОФЗ и порядок компаний, но не порог рейтинга и не лимиты.
/// Диапазон доходности приходит с сервера: он считает его по бумагам, которые сейчас подходят профилю.
public enum PortfolioConstructor {
    /// Выбор клиента. Пустой выбор — сборка ровно по профилю, как до конструктора.
    public struct Choice: Equatable {
        /// Срок в месяцах; nil — весь срок профиля.
        public var termMonths: Int?
        /// Целевая доходность к погашению, %; nil — доходность профиля.
        public var targetYield: Double?
        public init(termMonths: Int? = nil, targetYield: Double? = nil) {
            self.termMonths = termMonths; self.targetYield = targetYield
        }
    }

    /// Доходность, до которой доходит бегунок на выбранный срок.
    public struct YieldRange: Equatable {
        public let min: Double
        public let max: Double
        /// Доходность портфеля ровно по профилю: отсюда бегунок стартует.
        public let profile: Double
    }

    // MARK: срок

    /// Короче года портфель не собирается: бумаги с погашением ближе полугода в подбор не идут.
    static let minTerm = 12

    /// Шаг бегунка срока: месяц на коротком горизонте, квартал и полгода на длинном.
    public static func termStep(horizon: Int) -> Int { horizon <= 24 ? 1 : horizon <= 60 ? 3 : 6 }

    /// Есть ли из чего выбирать: при сроке профиля в год бегунка нет.
    public static func hasTermChoice(horizon: Int) -> Bool { horizon > minTerm }

    /// Выбранный срок; срок, которого в профиле больше нет, возвращается к сроку профиля.
    public static func term(_ choice: Choice, horizon: Int) -> Int {
        guard let months = choice.termMonths, hasTermChoice(horizon: horizon) else { return horizon }
        return Swift.min(Swift.max(months, minTerm), horizon)
    }

    /// Положение бегунка → срок: по шагу от года, правый край даёт срок профиля целиком (nil).
    public static func snapTerm(_ value: Double, horizon: Int) -> Int? {
        let step = Double(termStep(horizon: horizon))
        if value >= Double(horizon) - step / 2 { return nil }
        let months = Double(minTerm) + ((value - Double(minTerm)) / step).rounded() * step
        return Swift.min(Swift.max(Int(months), minTerm), horizon)
    }

    /// «2 года», «1,5 года», «1 год 3 мес.».
    public static func termText(_ months: Int) -> String {
        let years = months / 12, rest = months % 12
        if rest == 0 { return yearsTxt(months) }
        if years == 0 { return "\(months) мес." }
        if rest == 6 { return "\(years),5 года" }
        return "\(yearsTxt(years * 12)) \(rest) мес."
    }

    // MARK: запрос диапазона

    /// Для чего посчитан диапазон: профиль без сохранённой суммы, срок и сумма покупки.
    public struct RangeKey: Equatable {
        public let profile: Decl?
        public let months: Int
        public let amount: Int?
    }

    /// Сколько секунд ответ о диапазоне считается свежим: рынок за это время почти не двигается,
    /// а экран открывается сразу с числом.
    public static let rangeFreshness: TimeInterval = 300

    public static func isFresh(_ at: Date?, now: Date = Date()) -> Bool {
        guard let at else { return false }
        return now.timeIntervalSince(at) < rangeFreshness
    }

    // MARK: доходность

    /// Диапазон бегунка из ответа сервера. Ответ на другой срок или без разброса бегунка не даёт.
    static func range(_ response: BConstructorRange?, termMonths: Int) -> YieldRange? {
        guard let r = response, r.term_months == termMonths,
              let low = r.yield_min_pct, let high = r.yield_max_pct, let profile = r.yield_profile_pct,
              high - low >= 0.2 else { return nil }
        return YieldRange(min: low, max: high, profile: Swift.min(high, Swift.max(low, profile)))
    }

    /// Единственная достижимая доходность: сервер посчитал её на этот срок, но выбирать не из чего
    /// (например, лимит на компанию отсёк все компании и остались только ОФЗ). Её показываем числом
    /// без бегунка, а не прочерком: прочерк выглядел как зависший расчёт (ручной тест 3 декабря 2026).
    static func fixedYield(_ response: BConstructorRange?, termMonths: Int) -> Double? {
        guard range(response, termMonths: termMonths) == nil, let r = response, r.term_months == termMonths,
              let low = r.yield_min_pct, let high = r.yield_max_pct else { return nil }
        return Swift.min(high, Swift.max(low, r.yield_profile_pct ?? low))
    }

    /// Доходность на бегунке: цель клиента в пределах диапазона или доходность профиля.
    public static func yield(_ choice: Choice, _ range: YieldRange) -> Double {
        guard let target = choice.targetYield else { return range.profile }
        return Swift.min(range.max, Swift.max(range.min, target))
    }

    /// Положение бегунка → цель: шаг 0,1; у доходности профиля бегунок «прилипает», и цели нет (nil).
    public static func snapYield(_ value: Double, _ range: YieldRange) -> Double? {
        let rounded = (Swift.min(range.max, Swift.max(range.min, value)) * 10).rounded() / 10
        return abs(rounded - range.profile) < 0.05 ? nil : rounded
    }

    /// Что уходит на сервер: выбор, совпадающий с профилем, не передаётся вовсе.
    /// Пока диапазон не пришёл, цель уходит как есть: сервер соберёт ближайший к ней портфель.
    public static func request(_ choice: Choice, horizon: Int, range: YieldRange?) -> (termMonths: Int?, targetYield: Double?) {
        let months = term(choice, horizon: horizon)
        var target = choice.targetYield
        if let range, target != nil {
            let value = self.yield(choice, range)
            target = abs(value - range.profile) < 0.05 ? nil : value
        }
        return (months < horizon ? months : nil, target)
    }
}
