import Foundation

// MARK: - Демо-универсум (ОФЗ + вымышленные эмитенты, цены условные)

public struct Bond: Identifiable, Hashable {
    public let id: String, name: String, issuer: String, sector: String, rating: String
    public let ytm: Double, price: Double, nkd: Double, coupon: Double
    public let freq: Int, mat: String, dur: Double, turnover: Double
    public let gov: Bool, qual: Bool
}

private func bd(_ id: String, _ n: String, _ i: String, _ s: String, _ r: String, _ y: Double, _ p: Double, _ k: Double,
                _ c: Double, _ f: Int, _ m: String, _ d: Double, _ t: Double, _ g: Bool = false, _ q: Bool = false) -> Bond {
    Bond(id: id, name: n, issuer: i, sector: s, rating: r, ytm: y, price: p, nkd: k, coupon: c, freq: f, mat: m, dur: d, turnover: t, gov: g, qual: q)
}

public let UNIVERSE: [Bond] = [
    bd("ofz32", "ОФЗ 26232", "Минфин", "ОФЗ", "AAA", 14.6, 92.1, 12.4, 6.0, 2, "2027-10", 0.9, 9e8, true),
    bd("ofz36", "ОФЗ 26236", "Минфин", "ОФЗ", "AAA", 14.9, 86.4, 18.1, 5.7, 2, "2028-05", 1.4, 7e8, true),
    bd("ofz37", "ОФЗ 26237", "Минфин", "ОФЗ", "AAA", 15.1, 84.2, 9.6, 6.7, 2, "2029-03", 2.1, 6.5e8, true),
    bd("ofz42", "ОФЗ 26242", "Минфин", "ОФЗ", "AAA", 15.3, 88.9, 21.0, 9.0, 2, "2029-08", 2.4, 8e8, true),
    bd("ofz35", "ОФЗ 26235", "Минфин", "ОФЗ", "AAA", 15.7, 71.36, 6.2, 5.9, 2, "2031-03", 3.6, 1.2e9, true),
    bd("enr", "Энерготранс 001Р-02", "Энерготранс", "энергетика", "AA-", 17.1, 98.4, 14.2, 16.5, 12, "2028-09", 1.7, 6e7),
    bd("mrs7", "Межрегион-Сеть БО-07", "Межрегион-Сеть", "энергетика", "AA", 16.2, 99.1, 8.0, 15.8, 4, "2029-04", 2.2, 4.5e7),
    bd("mrs5", "Межрегион-Сеть БО-05", "Межрегион-Сеть", "энергетика", "AA", 15.6, 99.6, 11.0, 15.2, 4, "2027-10", 0.8, 3.8e7),
    bd("tlk1", "Телеком-Линк 002Р-01", "Телеком-Линк", "связь", "AA", 16.4, 100.2, 21.3, 16.9, 12, "2028-02", 1.2, 8e7),
    bd("tlk4", "Телеком-Линк 001Р-04", "Телеком-Линк", "связь", "AA", 15.8, 99.7, 6.6, 15.5, 12, "2027-08", 0.7, 5e7),
    bd("prl", "Вектор Лизинг БО-03", "Вектор Лизинг", "лизинг", "A-", 18.0, 100.1, 5.4, 18.2, 12, "2029-06", 2.2, 2.5e7),
    bd("vls", "Восток-Лизинг 001Р-04", "Восток-Лизинг", "лизинг", "A", 17.6, 99.6, 11.7, 17.5, 12, "2028-11", 1.8, 3e7),
    bd("sm11", "Северный металл БО-11", "Северный металл", "металлургия", "AA+", 15.9, 98.8, 3.1, 15.2, 4, "2029-09", 2.5, 1.2e8),
    bd("sm9", "Северный металл БО-09", "Северный металл", "металлургия", "AA+", 15.4, 99.8, 9.4, 15.0, 4, "2027-05", 0.5, 9e7),
    bd("niva", "Нива-Агро 001Р-03", "Нива-Агро", "АПК", "A", 18.4, 100.6, 16.9, 19.0, 12, "2028-06", 1.4, 1.8e7),
    bd("vagr", "Восток-Агро 002Р-01", "Восток-Агро", "АПК", "A-", 18.6, 99.0, 8.8, 18.0, 12, "2027-06", 0.6, 1.4e7),
    bd("mrd", "Банк Меридиан 001Р-05", "Банк Меридиан", "банки", "AA-", 16.6, 99.9, 7.7, 16.5, 4, "2027-12", 1.0, 5.5e7),
    bd("ftk", "Финтех-Кредит БО-02", "Финтех-Кредит", "банки", "A", 17.9, 99.8, 2.2, 18.0, 12, "2028-04", 1.3, 2e7),
    bd("rtp2", "Ритейл Плюс БО-02", "Ритейл Плюс", "ритейл", "A+", 17.2, 99.3, 12.2, 17.0, 12, "2029-02", 2.0, 3.5e7),
    bd("rtp1", "Ритейл Плюс БО-01", "Ритейл Плюс", "ритейл", "A+", 16.8, 100.0, 4.1, 16.6, 12, "2027-11", 0.9, 2.6e7),
    bd("gst", "ГородСтрой 001Р-01", "ГородСтрой", "девелопмент", "A", 19.5, 97.9, 9.9, 19.0, 12, "2028-08", 1.6, 2.2e7),
    bd("dvg", "ДевелопментГрупп 002Р-02", "ДевелопментГрупп", "девелопмент", "BBB+", 21.4, 96.2, 3.0, 20.0, 12, "2028-03", 1.2, 1.1e7),
    bd("hpu", "Химпром-Юг БО-04", "Химпром-Юг", "химия", "A+", 17.4, 98.5, 4.8, 16.8, 4, "2030-03", 2.8, 2.8e7),
    bd("trl", "ТрансЛогистик 001Р-02", "ТрансЛогистик", "транспорт", "AA-", 16.9, 99.4, 13.6, 16.6, 12, "2029-11", 2.6, 4e7),
    bd("psr", "Порт-Сервис 001Р-01", "Порт-Сервис", "транспорт", "A-", 18.3, 100.4, 19.8, 18.5, 12, "2027-09", 0.8, 1.5e7),
    bd("nfs", "Нефтесервис БО-06", "Нефтесервис", "нефтегаз", "AA", 16.0, 98.9, 6.3, 15.5, 4, "2030-06", 3.0, 5e7),
    bd("esc", "Энергосбыт-Центр 001Р-01", "Энергосбыт-Центр", "энергетика", "A+", 17.0, 99.5, 10.1, 16.8, 12, "2030-09", 3.1, 2.6e7),
    bd("cfr", "Цифра-Холдинг 001Р-01", "Цифра-Холдинг", "IT", "A", 18.1, 100.0, 4.4, 18.0, 12, "2029-10", 2.5, 3.3e7),
    bd("mfo", "МикроЗайм БО-01", "МикроЗайм", "МФО", "BB", 25.0, 95.0, 8.0, 22.0, 12, "2028-01", 1.0, 8e6, false, true),
]
public let UB: [String: Bond] = Dictionary(uniqueKeysWithValues: UNIVERSE.map { ($0.id, $0) })
public func B(_ id: String) -> Bond { UB[id]! }
let SECTORS: [String] = {
    var seen = Set<String>(); var out: [String] = []
    for b in UNIVERSE where !b.gov { if seen.insert(b.sector).inserted { out.append(b.sector) } }
    return out
}()

// MARK: - Допущения ядра

public enum CFG {
    public static let ndfl = 0.13, comm = 0.003, spread = 0.0015, agentFee = 0.5, shockPP = 2.0, durTol = 0.6
    static let sectorMax = 3, ofzMinShare = 0.2, liqPct = 10.0, drop = 0.035
    static let depositPath: [Double] = [12.5, 10.5, 9, 8.5, 8]
    /// Пример формы графика. Заменить помесячными доходностями из бэктеста, %.
    static let backtestAgent: [Double] = [1.4, 1.3, 1.2, 1, 0.4, -0.5, -0.8, -0.2, 0.5, 0.6, -0.6, 0.2, 4.4, 3.8, 3.5, 2.8, 3.2, 2.9, 3.3, 2.7, 2.3, 2.5, 2.1, 2.2]
    static let backtestDeposit: [Double] = [15, 15, 15.5, 15.5, 16, 16.5, 17, 18, 19, 20, 21, 22, 22, 21.5, 21, 20.5, 20, 19, 18.5, 18, 17.5, 17, 16.5, 16]
}
let RATING = ["AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-", "BB+", "BB"]
public func rIdx(_ r: String) -> Int { RATING.firstIndex(of: r) ?? 99 }

// MARK: - Рынок, декларация, позиции

public struct Market: Codable {
    var key = 14.0
    var ver = 0
    var r: [String: String] = [:]
    var p: [String: Double] = [:]
    var y: [String: Double] = [:]
    init() { for b in UNIVERSE { r[b.id] = b.rating; p[b.id] = b.price; y[b.id] = b.ytm } }
    public func rat(_ b: Bond) -> String { r[b.id] ?? b.rating }
    public func px(_ b: Bond) -> Double { p[b.id] ?? b.price }
    public func ytm(_ b: Bond) -> Double { y[b.id] ?? b.ytm }
    func cost(_ b: Bond) -> Double { px(b) * 10 + b.nkd }
}

public struct Decl: Codable, Equatable {
    var horizon_months = 36
    var amount_rub = 1_000_000
    var max_drawdown_pct = 5.0
    var min_rating = "A-"
    var excluded_sectors = ["девелопмент"]
    var max_issuer_share_pct = 10.0
    var min_issues = 10
    var liquidity_limit_pct_of_daily_turnover = 10.0
    var coupon_policy = "reinvest"
    var switch_threshold_rub = 1000
    var qualified_investor = false
    /// Тип инвестиционного профиля (ProfileKind) и деление шкалы риска, выбранное в анкете.
    var profile_type: String? = nil
    var risk_level: Int? = nil
    /// Ответы анкеты по шагам.
    var answers: [String: [String]]? = nil
    /// Доля ОФЗ в портфеле, %: не меньше min и не больше max. max 0 — ОФЗ не покупать; нет значения — без верхней границы.
    var min_gov_share_pct: Double? = nil
    var max_gov_share_pct: Double? = nil
    /// Способ покупки облигаций: "market" — по рынку, "week_vwap" — лимитная заявка по средней цене недели.
    var buy_price_mode: String? = nil
    /// Поручения агенту.
    var instructions: [DeclInstruction]? = nil
    /// false — профиль изменён в чате и ждёт подтверждения клиента.
    var confirmed: Bool? = nil
}

public struct Holding: Identifiable, Hashable, Codable { public var id: String; public var qty: Int; var buy: Double }
struct Warn: Codable { let text: String; let fix: Int }
public struct Plan: Codable { var hold: [Holding]; var cash: Double; var warn: [Warn] }
public struct Metrics: Codable { public var inv, val, cash, gross, dur, net: Double; public var avg: String; public var dd, maxIss: Double; public var count: Int }
struct Check: Identifiable, Codable { let id = UUID(); let text: String; let ok: Bool }
enum Side: Codable { case sell, buy }
struct Order: Identifiable, Codable { let id = UUID(); let side: Side; let bid: String; let qty: Int; let price: Double }

// MARK: - Форматирование

private let nfmt: NumberFormatter = {
    let f = NumberFormatter(); f.locale = Locale(identifier: "ru_RU"); f.numberStyle = .decimal
    f.maximumFractionDigits = 0; f.groupingSeparator = "\u{00A0}"; return f
}()
public func rub(_ n: Double) -> String {
    let r = n.rounded()
    return (r < 0 ? "−" : "") + (nfmt.string(from: NSNumber(value: abs(r))) ?? "0") + "\u{00A0}₽"
}
private let nfmt2: NumberFormatter = {
    let f = NumberFormatter(); f.locale = Locale(identifier: "ru_RU"); f.numberStyle = .decimal
    f.minimumFractionDigits = 2; f.maximumFractionDigits = 2; f.groupingSeparator = "\u{00A0}"; f.decimalSeparator = ","; return f
}()
/// Сумма с копейками и разделителем разрядов: 1 002,00 ₽.
public func rub2(_ n: Double) -> String { (nfmt2.string(from: NSNumber(value: n)) ?? "0,00") + "\u{00A0}₽" }
private let nfmtT: NumberFormatter = {
    let f = NumberFormatter(); f.locale = Locale(identifier: "ru_RU"); f.numberStyle = .decimal
    f.minimumFractionDigits = 0; f.maximumFractionDigits = 2; f.groupingSeparator = "\u{00A0}"; f.decimalSeparator = ","; return f
}()
/// Сумма без конечных нулей, как в Т‑Инвестициях: 1 002 ₽, 713,6 ₽, 9 664,81 ₽.
public func rubT(_ n: Double) -> String {
    (nfmtT.string(from: NSNumber(value: (n * 100).rounded() / 100)) ?? "0") + "\u{00A0}₽"
}
/// Сумма со знаком: +1 185 ₽, −2 972,02 ₽.
public func signedRub(_ v: Double) -> String { (v > 0 ? "+" : v < 0 ? "−" : "") + rubT(abs(v)) }
func srub(_ n: Double) -> String { (n.rounded() > 0 ? "+" : "") + rub(n) }
public func num(_ x: Double, _ d: Int = 1) -> String {
    let s = String(format: "%.\(d)f", abs(x)).replacingOccurrences(of: ".", with: ",")
    return (x < 0 && s.contains(where: { $0 != "0" && $0 != "," }) ? "−" : "") + s
}
/// Число без конечных нулей: 1,2 вместо 1,20; 0,04 остаётся 0,04.
public func numT(_ x: Double, _ d: Int = 2) -> String {
    var s = num(x, d)
    guard s.contains(",") else { return s }
    while s.hasSuffix("0") { s.removeLast() }
    if s.hasSuffix(",") { s.removeLast() }
    return s
}
public func pct(_ x: Double, _ d: Int = 1) -> String { num(x, d) + "%" }
public func plural(_ n: Int, _ f: [String]) -> String {
    let n = abs(n) % 100, a = n % 10
    if n > 10 && n < 20 { return f[2] }
    if a > 1 && a < 5 { return f[1] }
    if a == 1 { return f[0] }
    return f[2]
}
func yearsTxt(_ m: Int) -> String { m % 12 == 0 ? "\(m / 12) \(plural(m / 12, ["год", "года", "лет"]))" : "\(m) мес." }
private let MDAT = ["январю", "февралю", "марту", "апрелю", "маю", "июню", "июлю", "августу", "сентябрю", "октябрю", "ноябрю", "декабрю"]
let MSH = ["янв.", "февр.", "мар.", "апр.", "мая", "июн.", "июл.", "авг.", "сент.", "окт.", "нояб.", "дек."]
func byDat(_ m: Int) -> String { let t = 10 + m; return "к \(MDAT[t % 12]) \(2026 + t / 12)" }
public func monthsTo(_ mat: String) -> Int {
    let a = mat.split(separator: "-").map { Int($0) ?? 0 }
    return (a[0] - 2026) * 12 + (a[1] - 1) - 10
}
func matTxt(_ b: Bond) -> String { let a = b.mat.split(separator: "-"); return "\(a[1]).\(a[0])" }
public func termTxt(_ b: Bond) -> String {
    let m = monthsTo(b.mat), y = m / 12, r = m % 12
    var s = "на "
    if y > 0 { s += "\(y) г" }
    if y > 0 && r > 0 { s += " " }
    if r > 0 { s += "\(r) мес" }
    return s
}
func stars(_ b: Bond, _ m: Market) -> String { let i = rIdx(m.rat(b)); return String(repeating: "★", count: i <= 3 ? 3 : i <= 6 ? 2 : 1) }
public func capFirst(_ s: String) -> String { s.prefix(1).uppercased() + s.dropFirst() }

// MARK: - Расчётное ядро

func eligible(_ d: Decl, _ b: Bond, _ m: Market) -> Bool {
    let mt = monthsTo(b.mat)
    return (!b.qual || d.qualified_investor) && rIdx(m.rat(b)) <= rIdx(d.min_rating)
        && !d.excluded_sectors.contains(b.sector) && mt > 0 && mt <= d.horizon_months
}
func netY(_ g: Double, _ months: Int) -> Double {
    g * (1 - CFG.ndfl) - CFG.agentFee - CFG.comm * 100 / max(Double(months) / 12, 1)
}

func build(_ d: Decl, _ m: Market) -> Plan {
    let el = UNIVERSE.filter { eligible(d, $0, m) }
    let maxDur = min(Double(d.horizon_months) / 12, d.max_drawdown_pct / CFG.shockPP)
    let gov = el.filter { $0.gov && $0.dur <= maxDur * 1.3 }.sorted { m.ytm($0) > m.ytm($1) }
    let corpAll = el.filter { !$0.gov && $0.dur <= maxDur * 1.3 }.sorted { m.ytm($0) > m.ytm($1) }
    let n = max(d.min_issues, 12), gT = min(2, gov.count)
    var corp: [Bond] = []; var sc: [String: Int] = [:]; var iss = Set<String>()
    for b in corpAll {
        if corp.count >= n - gT { break }
        if (sc[b.sector] ?? 0) >= CFG.sectorMax || iss.contains(b.issuer) { continue }
        corp.append(b); sc[b.sector, default: 0] += 1; iss.insert(b.issuer)
    }
    let govP = Array(gov.prefix(max(gT, n - corp.count)))
    let k = Double(corp.count), g = Double(govP.count)
    let wc = k > 0 ? min(d.max_issuer_share_pct / 100, (1 - (g > 0 ? CFG.ofzMinShare : 0)) / k) : 0
    let wg = g > 0 ? (1 - k * wc) / g : 0
    var cash = Double(d.amount_rub); var hold: [Holding] = []
    for (b, w) in corp.map({ ($0, wc) }) + govP.map({ ($0, wg) }) {
        let c = m.cost(b)
        let q = Int(floor(Double(d.amount_rub) * w / (c * (1 + CFG.comm))))
        if q > 0 { hold.append(Holding(id: b.id, qty: q, buy: c)); cash -= Double(q) * c * (1 + CFG.comm) }
    }
    var warn: [Warn] = []
    if hold.count < d.min_issues {
        warn.append(Warn(text: "На срок \(yearsTxt(d.horizon_months)) \(plural(hold.count, ["подходит", "подходят", "подходят"])) \(hold.count) \(plural(hold.count, ["выпуск", "выпуска", "выпусков"])), а по профилю нужно не меньше \(d.min_issues).",
                         fix: hold.count >= 5 ? hold.count : 0))
    }
    return Plan(hold: hold, cash: cash, warn: warn)
}

func metr(_ hold: [Holding], _ cash: Double, _ d: Decl, _ m: Market) -> Metrics {
    var inv = 0.0
    for h in hold { inv += Double(h.qty) * m.cost(B(h.id)) }
    let val = inv + cash
    var gy = 0.0, du = 0.0, ri = 0.0, mi = 0.0
    for h in hold {
        let b = B(h.id), v = Double(h.qty) * m.cost(b), w = v / (inv > 0 ? inv : 1)
        gy += w * m.ytm(b); du += w * b.dur; ri += w * Double(rIdx(m.rat(b)))
        if !b.gov { mi = max(mi, v / val * 100) }
    }
    let ai = Int(ri.rounded())
    return Metrics(inv: inv, val: val, cash: cash, gross: gy, dur: du, net: netY(gy, d.horizon_months),
                   avg: ai < RATING.count ? RATING[ai] : "—", dd: du * CFG.shockPP, maxIss: mi, count: hold.count)
}

func checks(_ d: Decl, _ hold: [Holding], _ m: Metrics, _ mk: Market, _ orders: [Order] = []) -> [Check] {
    let yrs = Double(d.horizon_months) / 12
    return [
        Check(text: "Рейтинг каждой бумаги не ниже \(d.min_rating)", ok: hold.allSatisfy { rIdx(mk.rat(B($0.id))) <= rIdx(d.min_rating) }),
        Check(text: d.excluded_sectors.isEmpty ? "Все отрасли разрешены" : "Без отраслей: \(d.excluded_sectors.joined(separator: ", "))",
              ok: hold.allSatisfy { !d.excluded_sectors.contains(B($0.id).sector) }),
        Check(text: "Одна компания \(pct(m.maxIss)) из \(num(d.max_issuer_share_pct, 0))%", ok: m.maxIss <= d.max_issuer_share_pct + 0.05),
        Check(text: "Выпусков \(m.count), нужно не меньше \(d.min_issues)", ok: m.count >= d.min_issues),
        Check(text: "Заявки до \(num(CFG.liqPct, 0))% дневного оборота",
              ok: orders.allSatisfy { Double($0.qty) * mk.cost(B($0.bid)) <= B($0.bid).turnover * CFG.liqPct / 100 }),
        Check(text: "Доступно неквалифицированному инвестору", ok: d.qualified_investor || hold.allSatisfy { !B($0.id).qual }),
        Check(text: "Дюрация \(num(m.dur)) г. при сроке \(num(yrs, yrs.truncatingRemainder(dividingBy: 1) == 0 ? 0 : 1)) г.", ok: m.dur <= yrs + 1e-9),
        Check(text: "Просадка \(pct(m.dd)) из \(num(d.max_drawdown_pct, 0))%", ok: m.dd <= d.max_drawdown_pct + 0.01),
    ]
}

struct Projection { let agent, dep, diff, depAvg: Double }
func depGrow(_ y: Double) -> Double {
    var g = 1.0
    let fl = Int(y)
    for i in 0..<fl { g *= 1 + CFG.depositPath[min(i, 4)] / 100 }
    let fr = y - Double(fl)
    if fr > 0 { g *= pow(1 + CFG.depositPath[min(fl, 4)] / 100, fr) }
    return g
}
func project(_ amount: Double, _ net: Double, _ months: Int) -> Projection {
    let y = Double(months) / 12
    let a = amount * (pow(1 + net / 100, y) - 1), dp = amount * (depGrow(y) - 1)
    return Projection(agent: a, dep: dp, diff: a - dp, depAvg: (pow(depGrow(y), 1 / y) - 1) * 100)
}
func backtestSeries() -> ([Double], [Double]) {
    var a = [1.0], d = [1.0]
    for i in 0..<CFG.backtestAgent.count {
        a.append(a[i] * (1 + CFG.backtestAgent[i] / 100))
        d.append(d[i] * (1 + CFG.backtestDeposit[i] / 1200))
    }
    return (a, d)
}

// MARK: - Замена бумаги

struct SwitchCalc: Codable {
    let cid: String, sellQty: Int, sellPx, proceeds, commS, spread, pnl, tax: Double
    let q: Int, buy, commB, rest, exit: Double
    let before, after: Metrics
    let orders: [Order], nh: [Holding], chk: [Check]
}

func findRepl(_ hold: [Holding], _ d: Decl, _ m: Market, _ hid: String) -> [Bond] {
    let b = B(hid)
    let held = Set(hold.map { $0.id })
    let issHeld = Set(hold.filter { $0.id != hid }.map { B($0.id).issuer })
    var sc: [String: Int] = [:]
    for x in hold where x.id != hid { sc[B(x.id).sector, default: 0] += 1 }
    var tol = CFG.durTol; var c: [Bond] = []
    for _ in 0..<3 where c.count < 2 {
        c = UNIVERSE.filter { !$0.gov && !held.contains($0.id) && !issHeld.contains($0.issuer) && eligible(d, $0, m)
            && abs($0.dur - b.dur) <= tol && (sc[$0.sector] ?? 0) < CFG.sectorMax }
        tol += 0.6
    }
    if c.isEmpty { c = UNIVERSE.filter { $0.gov && eligible(d, $0, m) && abs($0.dur - b.dur) <= 1.5 } }
    return Array(c.sorted { m.ytm($0) > m.ytm($1) }.prefix(3))
}

func evalSwitch(_ hold: [Holding], _ cash: Double, _ d: Decl, _ m: Market, _ hid: String, _ cid: String) -> SwitchCalc {
    let h = hold.first { $0.id == hid }!, b = B(hid), c = B(cid)
    let pc = m.cost(b), proceeds = Double(h.qty) * pc, commS = proceeds * CFG.comm, spread = proceeds * CFG.spread
    let pnl = proceeds - Double(h.qty) * h.buy, tax = pnl > 0 ? pnl * CFG.ndfl : 0
    let avail = proceeds - commS - spread - tax, cc = m.cost(c), q = Int(floor(avail / (cc * (1 + CFG.comm))))
    let buy = Double(q) * cc, commB = buy * CFG.comm, rest = avail - buy - commB, exit = pnl - commS - spread - commB - tax
    let before = metr(hold, cash, d, m)
    let nh = hold.filter { $0.id != hid } + [Holding(id: cid, qty: q, buy: cc)]
    let after = metr(nh, cash + rest, d, m)
    let orders = [Order(side: .sell, bid: hid, qty: h.qty, price: m.px(b)),
                  Order(side: .buy, bid: cid, qty: q, price: (m.px(c) * 1.002 * 100).rounded() / 100)]
    return SwitchCalc(cid: cid, sellQty: h.qty, sellPx: m.px(b), proceeds: proceeds, commS: commS, spread: spread, pnl: pnl, tax: tax,
                      q: q, buy: buy, commB: commB, rest: rest, exit: exit, before: before, after: after,
                      orders: orders, nh: nh, chk: checks(d, nh, after, m, orders))
}

// MARK: - Проверка «все числа в тексте совпадают с расчётом»

func numTokens(_ s: String) -> [String] {
    guard let re = try? NSRegularExpression(pattern: "\\d+(?:[\u{00A0}\u{202F} ]\\d{3})*(?:,\\d+)?") else { return [] }
    let ns = s as NSString
    return re.matches(in: s, range: NSRange(location: 0, length: ns.length)).map {
        ns.substring(with: $0.range).replacingOccurrences(of: "\u{00A0}", with: "").replacingOccurrences(of: "\u{202F}", with: "").replacingOccurrences(of: " ", with: "")
    }
}
struct Verify { let n: Int; let ok: Int }
func verify(_ text: String, _ allowed: [String]) -> Verify {
    let al = Set(allowed.flatMap(numTokens))
    let t = numTokens(text)
    return Verify(n: t.count, ok: t.filter { al.contains($0) }.count)
}

// MARK: - Регулярки для разбора ответов

func rxMatch(_ s: String, _ p: String) -> [String]? {
    guard let re = try? NSRegularExpression(pattern: p, options: [.caseInsensitive]) else { return nil }
    let ns = s as NSString
    guard let m = re.firstMatch(in: s, range: NSRange(location: 0, length: ns.length)) else { return nil }
    return (0..<m.numberOfRanges).map { let r = m.range(at: $0); return r.location == NSNotFound ? "" : ns.substring(with: r) }
}
func rxHas(_ s: String, _ p: String) -> Bool { rxMatch(s, p) != nil }
