import Foundation

// Инвестиционные цели: модель и расчёты. Деньги считает этот код, модель в них не участвует.

enum GoalKind: String, Codable, CaseIterable, Identifiable {
    case flat, car, trip, study, cushion, custom
    var id: String { rawValue }

    var title: String {
        switch self {
        case .flat: return "Квартира"
        case .car: return "Машина"
        case .trip: return "Путешествие"
        case .study: return "Образование"
        case .cushion: return "Подушка безопасности"
        case .custom: return "Своя цель"
        }
    }

    /// Строка под названием в списке целей.
    var subtitle: String {
        switch self {
        case .flat: return "Первый взнос или вся сумма"
        case .car: return "Новая или с пробегом"
        case .trip: return "Билеты, отель и расходы"
        case .study: return "Вуз, курсы или языки"
        case .cushion: return "Запас на 3–6 месяцев"
        case .custom: return "Любая сумма и срок"
        }
    }

    var defaultTarget: Double {
        switch self {
        case .flat: return 3_000_000
        case .car: return 2_000_000
        case .trip: return 300_000
        case .study: return 600_000
        case .cushion: return 500_000
        case .custom: return 1_000_000
        }
    }

    var defaultMonths: Int {
        switch self {
        case .flat: return 60
        case .car: return 36
        case .trip: return 12
        case .study: return 36
        case .cushion: return 18
        case .custom: return 24
        }
    }

    /// Четыре этапа пути: каждый открывается на 25, 50, 75 и 100%.
    var stages: [String] {
        switch self {
        case .flat: return ["Фундамент", "Стены", "Крыша", "Ключи"]
        case .car: return ["Кузов", "Двигатель", "Салон", "Ключи"]
        case .trip: return ["Маршрут", "Билеты", "Отель", "Вылет"]
        case .study: return ["Выбор", "Поступление", "Учёба", "Диплом"]
        case .cushion: return ["Старт", "Половина", "Запас", "Защита"]
        case .custom: return ["Старт", "Разгон", "Рывок", "Цель"]
        }
    }
}

struct InvestGoal: Codable, Identifiable, Equatable {
    var id = UUID()
    var kind: GoalKind
    var title: String
    var target: Double
    var deadline: Date
    var monthly: Double
    /// Какая часть стоимости счёта работает на эту цель, %.
    var sharePct: Double
    var createdAt = Date()
    /// Последний этап, который клиент уже видел: новый показываем поздравлением.
    var seenStage = 0
}

/// Сколько уже накоплено на цель: доля текущей стоимости счёта.
func goalSaved(_ goal: InvestGoal, total: Double) -> Double { max(0, total) * max(0, goal.sharePct) / 100 }

func goalProgress(saved: Double, target: Double) -> Double { target > 0 ? min(1, max(0, saved / target)) : 0 }

/// Сколько этапов пройдено: 0-4.
func goalStageIndex(progress: Double) -> Int { min(4, Int((progress * 4 + 1e-9).rounded(.down))) }

/// Сумма, при которой открывается этап с номером index (0-3).
func goalStageAmount(target: Double, index: Int) -> Double { target * Double(index + 1) / 4 }

func goalMonthsBetween(_ from: Date, _ to: Date, calendar: Calendar = .init(identifier: .gregorian)) -> Int {
    max(0, calendar.dateComponents([.month], from: from, to: to).month ?? 0)
}

/// Срок до даты в целых месяцах для формы цели: до двух недель недостачи считаются полным месяцем.
/// Цель на 7 лет, открытая через минуту после сохранения, остаётся целью на 7 лет, а не на 6 лет 11 месяцев.
func goalTermMonths(_ from: Date, _ to: Date, calendar: Calendar = .init(identifier: .gregorian)) -> Int {
    goalMonthsBetween(from, calendar.date(byAdding: .day, value: 15, to: to) ?? to, calendar: calendar)
}

private func monthlyRate(_ annualPct: Double) -> Double { annualPct > 0 ? pow(1 + annualPct / 100, 1.0 / 12) - 1 : 0 }

/// Через сколько месяцев цель будет достигнута; nil — при таком взносе и доходности меньше чем за 50 лет не успеть.
func goalMonthsToReach(saved: Double, target: Double, monthly: Double, annualPct: Double) -> Int? {
    if saved >= target { return 0 }
    let rate = monthlyRate(annualPct)
    var balance = saved
    for month in 1...600 {
        balance = balance * (1 + rate) + max(0, monthly)
        if balance >= target { return month }
    }
    return nil
}

/// Какой взнос в месяц нужен, чтобы успеть за months месяцев.
func goalMonthlyNeeded(saved: Double, target: Double, months: Int, annualPct: Double) -> Double {
    guard months > 0 else { return max(0, target - saved) }
    let rate = monthlyRate(annualPct)
    if rate == 0 { return max(0, (target - saved) / Double(months)) }
    let growth = pow(1 + rate, Double(months))
    return max(0, (target - saved * growth) * rate / (growth - 1))
}

/// Минимальный взнос, с которым цель достигается к сроку: нужная сумма, округлённая вверх до 500 ₽.
func goalMonthlySuggested(saved: Double, target: Double, months: Int, annualPct: Double) -> Double {
    (goalMonthlyNeeded(saved: saved, target: target, months: months, annualPct: annualPct) / 500).rounded(.up) * 500
}

/// План в форме цели. Сумма, срок, взнос и доля портфеля связаны: меняется одно — пересчитывается зависящее от него.
/// Срок и взнос — два вида одного плана: срок задаёт минимальный взнос, взнос задаёт срок.
struct GoalPlan: Equatable {
    /// Срок в форме: от месяца до 20 лет.
    static let termRange = 1...240
    /// Что клиент задал последним; второе значение из него выводится. nil — сохранённая цель, которую ещё не меняли.
    enum Lead: Equatable { case term, payment }

    var target: Double
    var months: Int
    var monthly: Double
    var sharePct: Double
    /// Стоимость счёта и доходность портфеля после налога: по ним считается накопленное и прогноз.
    var total: Double
    var annualPct: Double
    var lead: Lead?

    /// Новая цель: срок задан видом цели, взнос — минимальный для него.
    init(target: Double, months: Int, sharePct: Double, total: Double, annualPct: Double) {
        self.target = target; self.months = Self.clamped(months); self.monthly = 0; self.sharePct = sharePct
        self.total = total; self.annualPct = annualPct; lead = .term
        monthly = minimum
    }

    /// Сохранённая цель: срок и взнос остаются такими, какими их сохранил клиент.
    init(target: Double, months: Int, monthly: Double, sharePct: Double, total: Double, annualPct: Double) {
        self.target = target; self.months = Self.clamped(months); self.monthly = monthly; self.sharePct = sharePct
        self.total = total; self.annualPct = annualPct; lead = nil
    }

    private static func clamped(_ months: Int) -> Int { min(max(months, termRange.lowerBound), termRange.upperBound) }

    var saved: Double { max(0, total) * max(0, sharePct) / 100 }
    /// Минимальный взнос, с которым цель достигается к сроку.
    var minimum: Double { goalMonthlySuggested(saved: saved, target: target, months: months, annualPct: annualPct) }
    var forecast: Int? { goalMonthsToReach(saved: saved, target: target, monthly: monthly, annualPct: annualPct) }
    var alreadySaved: Bool { saved >= target }
    /// С таким взносом цель достигается к сроку.
    var reachable: Bool { forecast.map { $0 <= months } ?? false }
    /// Срок, за который цель достигается с текущим взносом; дольше 20 лет — 20 лет.
    private var termForPayment: Int { Self.clamped(forecast ?? Self.termRange.upperBound) }

    /// Клиент изменил сумму: срок прежний, взнос — минимальный для него.
    mutating func setTarget(_ value: Double) { target = value; monthly = minimum; lead = .term }
    /// Клиент изменил долю портфеля: накопленное другое, срок прежний, взнос — минимальный.
    mutating func setShare(_ value: Double) { sharePct = value; monthly = minimum; lead = .term }
    /// Клиент двигает бегунок срока: шаг полгода, взнос — минимальный для нового срока.
    mutating func setTerm(_ value: Double) {
        months = Self.clamped(max(6, Int((value / 6).rounded()) * 6)); monthly = minimum; lead = .term
    }
    /// Клиент вводит взнос: срок становится тем, за который цель достигается с таким взносом.
    mutating func setMonthly(_ value: Double) { monthly = max(0, value); months = termForPayment; lead = .payment }
    /// Ввод взноса закончен. Если с ним не накопить и за 20 лет, взнос становится минимальным для 20 лет.
    mutating func finishMonthly() {
        guard !reachable else { return }
        months = Self.termRange.upperBound; monthly = minimum
    }
    /// Клиент выбрал другой вид цели, не меняя сумму и срок: берутся значения этого вида.
    mutating func setDefaults(target: Double?, months: Int?) {
        if let target { self.target = target }
        if let months { self.months = Self.clamped(months) }
        monthly = minimum; lead = .term
    }
    /// Доходность портфеля уточнилась: выводимое значение пересчитывается, заданное клиентом остаётся.
    mutating func setYield(_ pct: Double) {
        annualPct = pct
        switch lead {
        case .term: monthly = minimum
        case .payment: months = termForPayment
        case nil: break
        }
    }
}

/// «2 года 6 месяцев», «8 месяцев».
func goalTermText(_ months: Int) -> String {
    let y = months / 12, m = months % 12
    var parts: [String] = []
    if y > 0 { parts.append("\(y) \(plural(y, ["год", "года", "лет"]))") }
    if m > 0 || y == 0 { parts.append("\(m) \(plural(m, ["месяц", "месяца", "месяцев"]))") }
    return parts.joined(separator: " ")
}

/// Успевает ли клиент к сроку: подпись и значение строки на экране цели.
struct GoalStatus: Equatable {
    let label: String
    let value: String
    let good: Bool

    init(forecast: Int?, left: Int) {
        guard let forecast else { label = "К сроку"; value = "Нужен взнос побольше"; good = false; return }
        if forecast == 0 { label = "Цель"; value = "Достигнута"; good = true }
        else if forecast > left { label = "Отстаёте"; value = "на \(goalTermText(forecast - left))"; good = false }
        else if left - forecast >= 1 { label = "Успеваете раньше"; value = "на \(goalTermText(left - forecast))"; good = true }
        else { label = "К сроку"; value = "Успеваете"; good = true }
    }
}

/// Главная кнопка на экране цели. Вкладывать можно только деньги, которые уже лежат на счёте:
/// взнос — это план пополнений, а сумма цели — итог, а не то, что есть сейчас.
enum GoalInvest: Equatable {
    /// Свободных денег хватает на покупку: агент получает запрос на эту сумму и срок цели.
    case invest(amount: Double, request: String)
    /// Свободных денег меньше минимальной покупки: сначала пополнить счёт.
    case topUp

    /// Меньше этой суммы агент портфель не собирает.
    static let minimum = 1000.0

    init(cash: Double, months: Int) {
        let amount = cash.rounded(.down)
        self = amount >= Self.minimum ? .invest(amount: amount, request: "Собери портфель на \(rub(amount)) на \(Self.term(months))") : .topUp
    }

    /// Срок для запроса: целые годы — годами, иначе месяцами. Агент читает одно число со словом «лет» или «месяцев».
    static func term(_ months: Int) -> String {
        let m = max(1, months)
        return m % 12 == 0 ? "\(m / 12) \(plural(m / 12, ["год", "года", "лет"]))" : "\(m) \(plural(m, ["месяц", "месяца", "месяцев"]))"
    }

    var title: String {
        switch self {
        case .invest(let amount, _): return "Вложить \(rub(amount))"
        case .topUp: return "Пополнить счёт"
        }
    }
}
