import SwiftUI

// Инвестиционный профиль клиента: семь типов, анкета и расчёт типа по ответам.
// Профиль задаёт рамку, которой придерживается агент: рейтинг бумаг, допустимое снижение, лимиты.

/// Тип профиля: от самого осторожного к самому рискованному.
public enum ProfileKind: String, CaseIterable, Identifiable, Codable {
    case conservative, moderate_conservative, rational, moderate_aggressive, aggressive, super_aggressive, professional
    public var id: String { rawValue }
    /// Деление на шкале риска, 1…7.
    var level: Int { (Self.allCases.firstIndex(of: self) ?? 0) + 1 }
    static func at(_ level: Int) -> ProfileKind { allCases[min(allCases.count, max(1, level)) - 1] }

    var name: String {
        switch self {
        case .conservative: return "Консервативный"
        case .moderate_conservative: return "Умеренно консервативный"
        case .rational: return "Рациональный"
        case .moderate_aggressive: return "Умеренно агрессивный"
        case .aggressive: return "Агрессивный"
        case .super_aggressive: return "Сверхагрессивный"
        case .professional: return "Профессиональный"
        }
    }
    /// Минимальный рейтинг бумаг в портфеле.
    var minRating: String { ["AAA", "AA-", "A+", "A-", "BBB+", "BBB-", "BB-"][level - 1] }
    /// Допустимое временное снижение стоимости портфеля, %.
    var drawdown: Double { [3, 5, 8, 12, 18, 25, 40][level - 1] }
    /// Ориентир доходности к погашению относительно ОФЗ.
    var yieldText: String {
        ["на уровне ОФЗ", "ОФЗ + 1–2 п.п.", "ОФЗ + 2–4 п.п.", "ОФЗ + 3–5 п.п.", "ОФЗ + 5–8 п.п.", "ОФЗ + 8–10 п.п.", "ОФЗ + 10 п.п. и выше"][level - 1]
    }
    /// Тот же ориентир для фразы: «на 3–5 п.п. выше ОФЗ».
    private var yieldPhrase: String {
        ["на уровне ОФЗ", "на 1–2\u{00A0}п.п. выше ОФЗ", "на 2–4\u{00A0}п.п. выше ОФЗ", "на 3–5\u{00A0}п.п. выше ОФЗ", "на 5–8\u{00A0}п.п. выше ОФЗ",
         "на 8–10\u{00A0}п.п. выше ОФЗ", "на 10\u{00A0}п.п. и более выше ОФЗ"][level - 1]
    }
    private var riskWord: String { ["минимальный", "низкий", "умеренный", "средний", "высокий", "очень высокий", "максимальный"][level - 1] }
    private var papers: String {
        switch self {
        case .conservative: return "ОФЗ и облигации компаний с высшим рейтингом AAA"
        case .moderate_conservative: return "ОФЗ и облигации компаний с рейтингом от AA-"
        case .rational: return "ОФЗ и облигации компаний с рейтингом от A+"
        case .moderate_aggressive: return "облигации компаний с рейтингом от A- и ОФЗ"
        case .aggressive: return "облигации компаний с рейтингом от BBB+"
        case .super_aggressive: return "облигации с рейтингом от BBB-, в том числе высокодоходные"
        case .professional: return "облигации с рейтингом от BB-, в том числе высокодоходные выпуски небольших компаний"
        }
    }
    /// «Ваша цель»: что клиент принимает и что входит в портфель.
    var goal: String {
        let head = self == .conservative
            ? "Ваша цель — сохранить деньги. Ориентир доходности — на уровне ОФЗ."
            : "Вы готовы принять \(riskWord) уровень риска ради доходности к погашению \(yieldPhrase)."
        let tail = self == .professional ? " Риск каждого эмитента вы оцениваете сами." : ""
        return "\(head) В портфель входят \(papers). Цена облигаций может временно снижаться; к погашению выпуск возвращает номинал, если эмитент платит по долгам.\(tail)"
    }
    /// Коротко о составе: подпись под шкалой риска.
    var papersShort: String { level == 1 ? "ОФЗ и рейтинг AAA" : "Рейтинг бумаг от \(minRating)" }
    var riskText: String { "Временное снижение стоимости портфеля — до \(num(drawdown, 0))%" }
    /// Цвет профиля: серебро → бирюза → зелёный → золото → бронза → розовый → красный.
    var tintHex: UInt32 { [0xB9BEC7, 0x4FB8B0, 0x4FA36A, 0xC9A63C, 0xC8813F, 0xC65A86, 0xD43A3A][level - 1] }
    var tint: Color { Color(hex: tintHex) }
    /// Спокойные профили носят щит, рискованные — молнию.
    var calm: Bool { level <= 3 }
}

/// Поручение агенту: постоянное указание клиента.
public struct DeclInstruction: Codable, Equatable, Identifiable {
    public var id: String
    public var text: String
    public var created_at: String? = nil
    /// Вид поручения: text, coupons, sector, gov_share, issuer_limit, deadline.
    public var kind: String? = nil
    /// Что поручение изменило: строка под ним в «Моём профиле».
    public var effect: String? = nil

    /// Значок по виду поручения — тот же в чате и в профиле.
    static func icon(_ kind: String?) -> String {
        switch kind {
        case "coupons": return "arrow.triangle.2.circlepath"
        case "sector": return "nosign"
        case "gov_share": return "building.columns.fill"
        case "issuer_limit": return "chart.pie.fill"
        case "deadline": return "calendar"
        default: return "flag.fill"
        }
    }
}

extension Decl {
    static let issuerLimitChoices = [5, 10, 15, 20, 100]
    static let unlimitedIssuerLabel = "Без лимита на одну компанию"

    var kind: ProfileKind? { profile_type.flatMap(ProfileKind.init(rawValue:)) }
    /// Параметры типа профиля ложатся в ограничения: рейтинг и допустимое снижение.
    mutating func apply(_ k: ProfileKind) {
        profile_type = k.rawValue
        min_rating = k.minRating
        max_drawdown_pct = k.drawdown
    }
}

// MARK: - Анкета

/// `detail` — вторая строка варианта: что клиент получает вместе с этим выбором.
struct QuizOption: Identifiable, Hashable { let id: String; let label: String; var detail: String? = nil }

enum QuizStep: String, CaseIterable, Identifiable {
    case goal, horizon, age, knowledge, savings, income, expenses, obligations, coupons, risk, experience, issuer, issues, sectors, gov, buy
    var id: String { rawValue }
    var title: String {
        switch self {
        case .goal: return "Какая у вас цель?"
        case .horizon: return "На какой срок вкладываете?"
        case .age: return "Сколько вам лет?"
        case .knowledge: return "Что вы знаете об инвестициях?"
        case .savings: return "Сколько у вас сбережений и\u{00A0}инвестиций?"
        case .income: return "Ваш средний доход в месяц"
        case .expenses: return "Какая часть дохода уходит на расходы?"
        case .obligations: return "Есть ли кредиты и\u{00A0}другие обязательства?"
        case .coupons: return "Что делать с купонами?"
        case .issuer: return "Сколько портфеля можно вложить в одну компанию?"
        case .issues: return "Сколько разных выпусков облигаций должно быть в портфеле?"
        case .sectors: return "Какие отрасли исключить из портфеля?"
        case .gov: return "Какую часть портфеля выделить под облигации федерального займа?"
        case .risk: return "Какое временное снижение допустимо?"
        case .experience: return "С чем у вас был опыт за три года?"
        case .buy: return "Как покупать облигации?"
        }
    }
    var recommendedOption: String? {
        let defaults = Decl()
        switch self {
        case .issuer: return String(Int(defaults.max_issuer_share_pct))
        case .issues: return String(defaults.min_issues)
        case .buy: return BuyMode.market
        default: return nil
        }
    }
    var multi: Bool { self == .experience || self == .sectors }
    var options: [QuizOption] {
        func o(_ p: [(String, String)]) -> [QuizOption] { p.map { QuizOption(id: $0.0, label: $0.1) } }
        switch self {
        case .goal: return o([("save", "Сохранить деньги от инфляции"), ("income", "Получать регулярный доход с купонов"),
                              ("target", "Накопить на крупную покупку"), ("pension", "Прибавка к будущей пенсии"),
                              ("growth", "Заработать больше, чем на вкладе")])
        case .horizon: return o([("12", "До 1 года"), ("36", "От 1 до 3 лет"), ("60", "От 3 до 5 лет"), ("84", "Больше 5 лет")])
        case .age: return o([("u23", "До 23 лет"), ("24_40", "От 24 до 40 лет"), ("41_60", "От 41 до 60 лет"), ("60p", "Старше 60 лет")])
        case .knowledge: return o([("none", "Знаний нет"), ("basic", "Знаю основы: что такое облигация и купон"),
                                   ("edu", "Финансовое или экономическое образование"),
                                   ("cert", "Профессиональный сертификат: CFA, FRM, аттестат специалиста")])
        case .savings: return o([("none", "Нет"), ("lt500", "До 500 тыс. ₽"), ("500_2m", "От 500 тыс. до 2 млн ₽"),
                                 ("2_10m", "От 2 до 10 млн ₽"), ("gt10m", "Больше 10 млн ₽")])
        case .income: return o([("none", "Доходов нет"), ("lt100", "До 100 тыс. ₽"), ("100_300", "От 100 до 300 тыс. ₽"),
                                ("300_500", "От 300 до 500 тыс. ₽"), ("gt500", "Больше 500 тыс. ₽")])
        case .expenses: return o([("lt30", "До 30%"), ("30_50", "От 30% до 50%"), ("50_100", "От 50% до 100%"), ("gt100", "Больше, чем доход")])
        case .obligations: return o([("none", "Нет"), ("lt30", "Платежи до 30% дохода"), ("30_50", "Платежи от 30% до 50% дохода"),
                                     ("gt50", "Платежи больше 50% дохода")])
        case .coupons: return o([("reinvest", "Покупать на них новые облигации"), ("payout", "Оставлять на счёте")])
        case .issuer: return Decl.issuerLimitChoices.map { QuizOption(id: String($0), label: $0 == 100 ? Decl.unlimitedIssuerLabel : "До \($0)%") }
        case .issues: return [6, 8, 10, 12].map { QuizOption(id: String($0), label: "От \($0) выпусков") }
        case .sectors: return [QuizOption(id: "none", label: "Разрешить все отрасли")]
            + SECTORS.map { QuizOption(id: $0, label: capFirst($0)) }
        case .gov: return GovShare.choices.map { QuizOption(id: $0.id, label: $0.label) }
        case .buy: return BuyMode.choices.map { QuizOption(id: $0.id, label: $0.label, detail: $0.detail) }
        // Семь вариантов — семь профилей: чем больше допустимое снижение, тем выше ориентир доходности.
        case .risk: return ProfileKind.allCases.map {
            QuizOption(id: String($0.level), label: "До \(num($0.drawdown, 0))% портфеля", detail: "Доходность \($0.yieldText)")
        }
        case .experience: return o([("deposits", "Вклады"), ("bonds", "Облигации"), ("funds", "Фонды и ПИФы"), ("stocks", "Акции"),
                                    ("managed", "Автоследование, доверительное управление"),
                                    ("margin", "Маржинальная торговля, фьючерсы, опционы"), ("none", "Опыта нет")])
        }
    }
}

/// Ответы анкеты: по одному или нескольким вариантам на шаг и деление шкалы риска.
struct QuizState: Equatable {
    var step = 0
    var answers: [String: [String]] = [:]
    var risk = 2
    private var extraOptions: [QuizStep: [QuizOption]] = [:]

    init(previous: Decl? = nil) {
        guard let previous else { return }
        func percent(_ value: Double) -> String { String(value).replacingOccurrences(of: #"\.0$"#, with: "", options: .regularExpression) }
        let issuer = percent(previous.max_issuer_share_pct)
        let gov = GovShare.id(previous)
        let issues = String(previous.min_issues)
        let sectors = previous.excluded_sectors
        let saved: [(QuizStep, [QuizOption])] = [
            (.issuer, [QuizOption(id: issuer, label: "До \(issuer)%")]),
            (.issues, [QuizOption(id: issues, label: "От \(issues) выпусков")]),
            (.gov, [QuizOption(id: gov, label: GovShare.label(gov))]),
            (.buy, [QuizOption(id: BuyMode.id(previous), label: BuyMode.text(previous))]),
            (.sectors, sectors.isEmpty ? [QuizOption(id: "none", label: "Разрешить все отрасли")] :
                sectors.map { QuizOption(id: $0, label: capFirst($0)) })
        ]
        for (step, choices) in saved {
            answers[step.rawValue] = choices.map(\.id)
            let standard = Set(step.options.map(\.id))
            extraOptions[step] = choices.filter { !standard.contains($0.id) }
        }
    }

    func options(for step: QuizStep) -> [QuizOption] {
        let all = step.options + (extraOptions[step] ?? [])
        // Консервативный профиль — это ОФЗ и рейтинг AAA: компаний с AAA на весь портфель на рынке нет.
        if step == .gov, assessProfile(self).kind == .conservative { return all.filter { $0.id != GovShare.none } }
        return all
    }

    var current: QuizStep { QuizStep.allCases[min(step, QuizStep.allCases.count - 1)] }
    func picked(_ s: QuizStep) -> [String] { answers[s.rawValue] ?? [] }
    var canGoOn: Bool { !picked(current).isEmpty }
    mutating func pick(_ id: String) {
        let s = current
        if s == .risk, let level = Int(id) { risk = level }
        guard s.multi else { answers[s.rawValue] = [id]; return }
        var a = picked(s)
        if id == "none" { a = a == ["none"] ? [] : ["none"] }
        else { a.removeAll { $0 == "none" }; if let i = a.firstIndex(of: id) { a.remove(at: i) } else { a.append(id) } }
        answers[s.rawValue] = a
    }
}

/// Тип профиля по ответам: выбранное деление шкалы, ограниченное тем, что клиент может себе позволить.
/// `why` — почему профиль осторожнее выбранного на шкале (пусто, если совпадает).
func assessProfile(_ q: QuizState) -> (kind: ProfileKind, why: String?) {
    func one(_ s: QuizStep) -> String { q.picked(s).first ?? "" }
    let exp = Set(q.picked(.experience))
    let securities = !exp.isDisjoint(with: ["bonds", "funds", "stocks", "managed", "margin"])
    let knows = one(.knowledge) != "none" && !one(.knowledge).isEmpty
    var caps: [(Int, String)] = []
    if one(.obligations) == "gt50" || one(.expenses) == "gt100" { caps.append((2, "большая часть дохода уходит на расходы и платежи")) }
    if one(.savings) == "none" { caps.append((3, "нет сбережений на случай, если деньги понадобятся раньше срока")) }
    if !knows && !securities { caps.append((3, "нет знаний и опыта с ценными бумагами")) }
    if one(.horizon) == "12" { caps.append((4, "срок до года — мало времени переждать снижение цены")) }
    if one(.goal) == "save" { caps.append((4, "ваша цель — сохранить деньги")) }
    if one(.income) == "none" { caps.append((4, "нет регулярного дохода")) }
    if !knows || !securities { caps.append((5, "мало опыта с ценными бумагами")) }
    if one(.obligations) == "30_50" || one(.expenses) == "50_100" { caps.append((5, "заметная часть дохода уходит на расходы и платежи")) }
    if one(.age) == "60p" { caps.append((5, "в вашем возрасте потери труднее восполнить")) }
    let pro = ["edu", "cert"].contains(one(.knowledge)) && exp.contains("bonds") && !exp.isDisjoint(with: ["stocks", "margin"])
    if !pro { caps.append((6, "профессиональный профиль — для тех, у кого есть образование и опыт сделок с облигациями и акциями")) }
    let cap = caps.min { $0.0 < $1.0 }
    if let cap, cap.0 < q.risk { return (.at(cap.0), cap.1) }
    return (.at(q.risk), nil)
}

/// Профиль из ответов анкеты: тип, срок, купоны и сами ответы — чтобы агент знал цели клиента.
func declFromQuiz(_ q: QuizState, base: Decl?) -> Decl {
    var d = base ?? Decl()
    if base == nil { d.excluded_sectors = [] }
    d.apply(assessProfile(q).kind)
    d.risk_level = q.risk
    d.answers = q.answers.merging(["risk": ["\(q.risk)"]]) { _, level in level }
    if let m = Int(q.picked(.horizon).first ?? "") { d.horizon_months = m }
    if let value = q.picked(.issuer).first.flatMap(Double.init) { d.max_issuer_share_pct = value }
    if let value = q.picked(.issues).first.flatMap(Int.init) { d.min_issues = value }
    if let id = q.picked(.gov).first { GovShare.apply(id, to: &d) }
    if let id = q.picked(.buy).first { d.buy_price_mode = id }
    let sectors = q.picked(.sectors)
    if !sectors.isEmpty { d.excluded_sectors = sectors.filter { $0 != "none" } }
    d.coupon_policy = q.picked(.coupons).first == "payout" ? "payout" : "reinvest"
    return d
}

/// Способ покупки облигаций — в анкете, в «Моём профиле» и на экране портфеля. По нему сервер ставит заявки:
/// по текущей цене — сразу; лимитной заявкой — не дороже средневзвешенной цены за неделю.
/// Выбор в профиле назван по цене, а не по типу заявки: «по текущей цене» уходит рыночной заявкой
/// и в песочнице, и на реальном счёте. Тип заявки показывает уже собранная корзина.
enum BuyMode {
    static let market = "market", weekVWAP = "week_vwap"
    static let choices: [(id: String, label: String, detail: String)] = [
        (market, "По текущей цене", "Сразу, рыночной заявкой"),
        (weekVWAP, "Лимитной заявкой", "Не дороже средней цены за неделю"),
    ]
    nonisolated static func id(_ d: Decl) -> String { d.buy_price_mode == weekVWAP ? weekVWAP : market }
    /// Способ покупки корзины без типа заявок: так подписаны корзины песочницы и старые корзины.
    nonisolated static func text(_ id: String?) -> String { id == weekVWAP ? "Лимитная заявка" : "По рынку" }
    /// Выбор в профиле и анкете.
    nonisolated static func text(_ d: Decl) -> String { id(d) == weekVWAP ? "Лимитная заявка" : "По текущей цене" }
    /// Способ покупки собранной корзины. Тип заявок сервер фиксирует при сборке, подпись берётся из него.
    nonisolated static func text(basket: BBasket, decl: Decl? = nil) -> String {
        basket.order_type == "ORDER_TYPE_LIMIT" ? "Лимитная заявка" : text(basket.price_policy ?? decl.map(id))
    }
}

/// Доля ОФЗ одним выбором — в анкете, в «Моём профиле» и на экране суммы.
/// «До X%» — верхняя граница, «От 50%» — нижняя, «Без минимальной доли» — без границ.
enum GovShare {
    static let none = "none", any = "any"
    static let choices: [(id: String, label: String, min: Double, max: Double)] = [
        (none, "Без ОФЗ", 0, 0), ("max:10", "До 10%", 0, 10), ("max:20", "До 20%", 0, 20), ("max:30", "До 30%", 0, 30),
        ("max:50", "До 50%", 0, 50), ("min:50", "От 50%", 50, 100), (any, "Без минимальной доли", 0, 100),
    ]

    private static func percent(_ value: Double) -> String { num(value, value.rounded() == value ? 0 : 1) }

    static func id(_ d: Decl) -> String {
        let maxShare = d.max_gov_share_pct ?? 100, minShare = d.min_gov_share_pct ?? 0
        if maxShare <= 0 { return Self.none }
        if maxShare < 100 { return "max:\(percent(maxShare))" }
        if minShare > 0 { return "min:\(percent(minShare))" }
        return Self.any
    }

    static func label(_ id: String) -> String {
        if let choice = choices.first(where: { $0.id == id }) { return choice.label }
        if id.hasPrefix("max:") { return "До \(id.dropFirst(4))%" }
        if id.hasPrefix("min:") { return "От \(id.dropFirst(4))%" }
        return choices.last!.label
    }

    static func apply(_ id: String, to d: inout Decl) {
        func value(_ s: Substring) -> Double { Double(s.replacingOccurrences(of: ",", with: ".")) ?? 0 }
        switch id {
        case Self.none: d.min_gov_share_pct = 0; d.max_gov_share_pct = 0
        case Self.any: d.min_gov_share_pct = 0; d.max_gov_share_pct = 100
        case _ where id.hasPrefix("max:"): d.min_gov_share_pct = 0; d.max_gov_share_pct = value(id.dropFirst(4))
        case _ where id.hasPrefix("min:"): d.min_gov_share_pct = value(id.dropFirst(4)); d.max_gov_share_pct = 100
        default: break
        }
    }

    /// Значение строки «Доля ОФЗ»: «Без ОФЗ», «до 20%», «от 50%», «Без минимальной доли».
    static func text(_ d: Decl) -> String {
        let id = id(d)
        return id == Self.none || id == Self.any ? label(id) : label(id).lowercased()
    }
}
