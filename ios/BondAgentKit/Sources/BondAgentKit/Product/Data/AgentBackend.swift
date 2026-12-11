import Foundation

// Клиент мобильного API бэкенда (backend/mobile_api.py).
// Агент, декларация, счета песочницы T-Invest и заявки с подтверждением.

public struct BackendConfig: Codable, Equatable {
    public static let defaultBaseURL = "http://127.0.0.1:8090"
    static let legacyBaseURL = "http://localhost:8090"
    public var enabled = true
    public var baseURL = BackendConfig.defaultBaseURL
    public var username = ""
    var password = ""
    var token = ""

    enum CodingKeys: String, CodingKey { case enabled, baseURL, username, token }
    public init() {}
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        enabled = try c.decodeIfPresent(Bool.self, forKey: .enabled) ?? true
        baseURL = try c.decodeIfPresent(String.self, forKey: .baseURL) ?? Self.defaultBaseURL
        username = try c.decodeIfPresent(String.self, forKey: .username) ?? ""
        token = try c.decodeIfPresent(String.self, forKey: .token) ?? ""
    }
    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(enabled, forKey: .enabled)
        try c.encode(baseURL, forKey: .baseURL)
        try c.encode(username, forKey: .username)
    }

    private static let key = "backend.config.v1"
    static func load() -> BackendConfig {
        guard let d = UserDefaults.standard.data(forKey: key), var c = try? JSONDecoder().decode(BackendConfig.self, from: d) else { return BackendConfig() }
        if c.baseURL.trimmingCharacters(in: CharacterSet(charactersIn: "/")) == legacyBaseURL {
            c.baseURL = defaultBaseURL
            c.save()
        }
        return c
    }
    func save() { if let d = try? JSONEncoder().encode(self) { UserDefaults.standard.set(d, forKey: Self.key) } }
}

public struct BAccount: Codable, Identifiable, Equatable { public let id: String; public let name: String; public let balance: Double }
struct BOrderInstrument: Codable, Identifiable, Equatable {
    let id: String
    let name: String
    let isin: String
}
struct BOrderInstruments: Decodable { let instruments: [BOrderInstrument] }
struct BOrderForm: Decodable, Equatable {
    let account_id: String
    let environment: String
    let instrument: BOrderInstrument
    let lot_size: Int
    let nominal_rub: Double?
    let accrued_rub: Double?
    let price_step: String?
    let suggested_price: String?
    let available_lots: Int?
    let quoted_at: String?
    let note: String
}

struct BPosition: Codable, Identifiable, Equatable {
    var id: String { instrument_uid ?? figi ?? UUID().uuidString }
    let instrument_uid: String?
    let figi: String?
    let ticker: String?
    let name: String?
    let instrument_type: String?
    let quantity: Double
    let current_price: Double
    let average_price: Double
    let expected_yield: Double
}
struct BPortfolio: Codable, Equatable {
    let account_id: String
    let total: Double
    let bonds: Double
    let currencies: Double
    let expected_yield: Double
    let positions: [BPosition]
}
/// Логотип эмитента: имя файла на CDN T-Invest и фирменный цвет.
struct BBrand: Codable, Equatable {
    var logo: String? = nil
    var color: String? = nil
}
struct BTable: Codable, Equatable {
    let title: String
    let columns: [String]
    let rows: [[JSONCell]]
    let notes: String?
    /// Логотипы по строкам таблицы облигаций; сервер может не прислать.
    var brands: [BBrand?]? = nil
    /// «ТИКЕР_КЛАСС» по строкам: из строки открывается карточка облигации.
    var instrument_ids: [String?]? = nil
    var id: String? = nil
    var csv: String? = nil
    var markdown: String? = nil
    var csv_name: String? = nil
    var markdown_name: String? = nil
}

/// Произвольный JSON из ответов T-Invest (статусы заявок, расчёты, результаты).
indirect enum JSONValue: Codable, Equatable {
    case s(String), n(Double), b(Bool), a([JSONValue]), o([String: JSONValue]), null
    func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .s(let value): try container.encode(value)
        case .n(let value): try container.encode(value)
        case .b(let value): try container.encode(value)
        case .a(let value): try container.encode(value)
        case .o(let value): try container.encode(value)
        case .null: try container.encodeNil()
        }
    }
    init(from d: Decoder) throws {
        let c = try d.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let v = try? c.decode(Bool.self) { self = .b(v) }
        else if let v = try? c.decode(Double.self) { self = .n(v) }
        else if let v = try? c.decode(String.self) { self = .s(v) }
        else if let v = try? c.decode([JSONValue].self) { self = .a(v) }
        else { self = .o((try? c.decode([String: JSONValue].self)) ?? [:]) }
    }
    subscript(_ k: String) -> JSONValue? { if case .o(let m) = self { return m[k] }; return nil }
    var text: String? {
        switch self {
        case .s(let v): return v
        case .n(let v): return v == v.rounded() && abs(v) < 1e12 ? String(Int(v)) : String(v)
        case .b(let v): return v ? "да" : "нет"
        default: return nil
        }
    }
    func pretty(_ indent: String = "") -> String {
        switch self {
        case .o(let m):
            return m.keys.sorted().map { k in
                let v = m[k]!
                if let t = v.text { return "\(indent)\(k): \(t)" }
                if case .null = v { return "\(indent)\(k): —" }
                return "\(indent)\(k):\n" + v.pretty(indent + "  ")
            }.joined(separator: "\n")
        case .a(let xs):
            if xs.isEmpty { return "\(indent)[]" }
            return xs.enumerated().map { i, v in
                if let t = v.text { return "\(indent)• \(t)" }
                return "\(indent)\(i + 1).\n" + v.pretty(indent + "  ")
            }.joined(separator: "\n")
        case .null: return "\(indent)—"
        default: return indent + (text ?? "")
        }
    }
}
enum JSONCell: Codable, Equatable, CustomStringConvertible {
    case s(String), n(Double), b(Bool), null
    func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .s(let value): try container.encode(value)
        case .n(let value): try container.encode(value)
        case .b(let value): try container.encode(value)
        case .null: try container.encodeNil()
        }
    }
    init(from d: Decoder) throws {
        let c = try d.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let v = try? c.decode(Bool.self) { self = .b(v) }
        else if let v = try? c.decode(Double.self) { self = .n(v) }
        else { self = .s((try? c.decode(String.self)) ?? "") }
    }
    /// Ячейка вида [текст](https://…) из markdown-таблицы агента.
    var link: (text: String, url: URL)? {
        guard case .s(let v) = self, v.hasPrefix("["), let mid = v.range(of: "]("), v.hasSuffix(")"),
              let u = URL(string: String(v[mid.upperBound..<v.index(before: v.endIndex)])) else { return nil }
        return (String(v[v.index(after: v.startIndex)..<mid.lowerBound]), u)
    }
    /// Число из ячейки: «13.87», «24 296,00».
    var number: Double? {
        switch self {
        case .n(let v): return v
        case .s(let v):
            let t = v.replacingOccurrences(of: " ", with: "").replacingOccurrences(of: "\u{00A0}", with: "").replacingOccurrences(of: ",", with: ".")
                .replacingOccurrences(of: "%", with: "").replacingOccurrences(of: "₽", with: "")
            return Double(t)
        default: return nil
        }
    }
    var description: String {
        switch self {
        case .s(let v): return link?.text ?? v
        case .n(let v): return v == v.rounded() && abs(v) < 1e12 ? String(Int(v)) : num(v, 2)
        case .b(let v): return v ? "да" : "нет"
        case .null: return "—"
        }
    }
}
extension JSONValue {
    /// Деньги T‑Invest: {"units","nano"} или {"value"}, число или строка.
    var moneyValue: Double? {
        switch self {
        case .n(let v): return v
        case .s(let v): return Double(v)
        case .o(let m):
            if let v = m["value"]?.moneyValue { return v }
            guard m["units"] != nil || m["nano"] != nil else { return nil }
            return (m["units"]?.moneyValue ?? 0) + (m["nano"]?.moneyValue ?? 0) / 1e9
        default: return nil
        }
    }
}

/// Итог заявки из расчёта T‑Invest (`orderPrice`), без арифметики на устройстве. У рыночной — по лучшей цене стакана.
func estimatedTotalRub(_ estimate: JSONValue?) -> Double? {
    guard let price = estimate?["orderPrice"] else { return nil }
    for key in ["totalOrderAmount", "totalAmount", "totalOrderPrice", "orderAmount", "amount"] {
        if let v = price[key]?.moneyValue, v != 0 { return abs(v) }
    }
    return nil
}

struct BOrder: Codable, Equatable, Identifiable {
    let request_id: String
    let account_id: String
    let instrument_id: String
    let instrument_name: String
    let quantity: Int
    var direction: String? = nil
    let price: String?
    let order_type: String?
    let rationale: String
    let status: String
    let confirmation_code: String
    var price_type: String? = nil
    var result: JSONValue? = nil
}
extension BOrder {
    var id: String { request_id }
    var isSell: Bool { direction == "ORDER_DIRECTION_SELL" }
    /// Отправленную заявку клиент снял на экране «Активные заявки».
    var withdrawn: Bool { status == "submitted" && result?["withdrawn"] == .b(true) }
    var directionText: String { isSell ? "Продажа" : "Покупка" }
    var modeText: String {
        switch order_type {
        case "ORDER_TYPE_MARKET": return "Рыночная"
        case "ORDER_TYPE_BESTPRICE": return "По лучшей цене"
        default: return "Лимитная"
        }
    }
    var priceText: String {
        guard let p = price else { return "при исполнении" }
        return price_type == "PRICE_TYPE_POINT" ? "\(p.replacingOccurrences(of: ".", with: ","))% номинала" : "\(p.replacingOccurrences(of: ".", with: ",")) ₽"
    }
}
struct BEvent: Codable, Equatable {
    let id: String?
    let label: String?
    let status: String?
    let detail: String?
    var tool: String? = nil
    var preview: String? = nil
    var url: String? = nil
}

struct ToolEventPresentation {
    let events: [BEvent]
    let summary: [String]

    init(_ input: [BEvent]) {
        var order: [String] = []
        var latest: [String: BEvent] = [:]
        for (index, event) in input.enumerated() {
            let key = event.id ?? "event-\(index)"
            if latest[key] == nil { order.append(key) }
            latest[key] = event
        }
        events = order.compactMap { latest[$0] }
        var labels: [String] = []
        var groups: [String: (count: Int, errors: Int)] = [:]
        for event in events {
            let label = event.label ?? "Проверка данных"
            if groups[label] == nil { labels.append(label) }
            let old = groups[label] ?? (0, 0)
            groups[label] = (old.count + 1, old.errors + (event.status == "error" ? 1 : 0))
        }
        summary = labels.map { label in
            let group = groups[label]!
            return (group.errors > 0 ? "✕ " : "✓ ") + label
                + (group.count > 1 ? " · \(group.count)" : "")
                + (group.errors > 0 ? " · ошибок: \(group.errors)" : "")
        }
    }
}
/// Корзина облигаций: несколько заявок на покупку, которые подтверждаются одним нажатием.
/// Все поля, кроме идентификатора, необязательные — старый или неполный ответ сервера не ломает чат.
struct BBasket: Codable, Equatable {
    var order_type: String? = nil
    struct Leg: Codable, Equatable {
        var instrument_id: String? = nil
        var name: String? = nil
        var isin: String? = nil
        var rating: String? = nil
        var yield_pct: Double? = nil
        var price_pct: Double? = nil
        /// Цена лимитной заявки, % номинала, когда клиент покупает не «по рынку».
        var limit_price_pct: Double? = nil
        var maturity: String? = nil
        var quantity: Double? = nil
        var amount_rub: Double? = nil
        var status: String? = nil
        var message: String? = nil
        var logo: String? = nil
        var logo_color: String? = nil
    }
    let request_id: String
    var status: String? = nil
    var title: String? = nil
    var budget_rub: Double? = nil
    var total_rub: Double? = nil
    var cash_left_rub: Double? = nil
    var avg_yield_pct: Double? = nil
    var legs: [Leg]? = nil
    var warnings: [String]? = nil
    /// Сколько добавить на счёт, чтобы набрать минимум выпусков профиля; nil — дело не в деньгах.
    var top_up_rub: Double? = nil
    /// Способ покупки из профиля на момент сборки: "market" или "week_vwap".
    var price_policy: String? = nil
    /// Режим, в котором собрана корзина: "sandbox" или "production". У старых корзин поля нет.
    var environment: String? = nil
}
/// Напоминание по бумагам в портфеле: оферта, колл эмитента или погашение (GET /v1/portfolio/reminders).
/// Обязателен только `id`; остальные поля сервер может не прислать — каждое разбираем отдельно.
struct BReminder: Decodable, Equatable, Identifiable {
    let id: String
    var date: String? = nil
    var days_left: Int? = nil
    /// put_offer, issuer_call или maturity.
    var kind: String? = nil
    var instrument_id: String? = nil
    var name: String? = nil
    var quantity: Double? = nil
    var title: String? = nil
    var text: String? = nil
    /// Вопрос, который клиент отправит агенту одним нажатием.
    var action: String? = nil

    private enum K: String, CodingKey { case id, date, days_left, kind, instrument_id, name, quantity, title, text, action }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: K.self)
        id = try c.decode(String.self, forKey: .id)
        date = try? c.decodeIfPresent(String.self, forKey: .date)
        days_left = (try? c.decodeIfPresent(Int.self, forKey: .days_left)) ?? (try? c.decodeIfPresent(Double.self, forKey: .days_left)).map { Int($0) }
        kind = try? c.decodeIfPresent(String.self, forKey: .kind)
        instrument_id = try? c.decodeIfPresent(String.self, forKey: .instrument_id)
        name = try? c.decodeIfPresent(String.self, forKey: .name)
        quantity = try? c.decodeIfPresent(Double.self, forKey: .quantity)
        title = try? c.decodeIfPresent(String.self, forKey: .title)
        text = try? c.decodeIfPresent(String.self, forKey: .text)
        action = try? c.decodeIfPresent(String.self, forKey: .action)
    }
}
/// Точка графика стоимости счёта: время с часовым поясом (ISO 8601) и стоимость в рублях.
struct BPoint: Decodable, Equatable {
    let date: Date?
    /// Точка линии: стоимость без влияния пополнений и выводов.
    let value: Double
    /// Стоимость счёта, какой она была в этот момент.
    var actual: Double? = nil

    private enum K: String, CodingKey { case t, value, actual }
    init(date: Date?, value: Double) { self.date = date; self.value = value }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: K.self)
        value = try c.decode(Double.self, forKey: .value)
        actual = (try? c.decodeIfPresent(Double.self, forKey: .actual)) ?? nil
        date = (try? c.decodeIfPresent(String.self, forKey: .t)).flatMap { $0.flatMap(BPoint.parse) }
    }

    private static let plain: ISO8601DateFormatter = { let f = ISO8601DateFormatter(); f.formatOptions = [.withInternetDateTime]; return f }()
    private static let fractional: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter(); f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]; return f
    }()
    static func parse(_ s: String) -> Date? { plain.date(from: s) ?? fractional.date(from: s) }
}

/// Облигация в обзоре счёта песочницы. Обязательны только количество и стоимость.
struct BOverviewPosition: Decodable, Equatable, Identifiable {
    var id: String { uid ?? figi ?? isin ?? ticker ?? name ?? "" }
    /// «ТИКЕР_КЛАСС» для карточки облигации.
    var instrumentId: String? {
        guard let t = ticker, !t.isEmpty, let c = class_code, !c.isEmpty else { return nil }
        return "\(t)_\(c)"
    }
    var uid: String? = nil
    var figi: String? = nil
    var ticker: String? = nil
    var class_code: String? = nil
    var name: String? = nil
    var isin: String? = nil
    /// Имя логотипа на CDN брендов T-Invest, например «binnopharmgrou.png».
    var logo: String? = nil
    var logo_color: String? = nil
    var quantity: Double = 0
    var price: Double? = nil
    var nkd: Double? = nil
    var average_price: Double? = nil
    /// Стоимость позиции с НКД.
    var value: Double = 0
    var pnl: Double? = nil
    var pnl_pct: Double? = nil
    /// Дата погашения «ГГГГ-ММ-ДД».
    var maturity: String? = nil
    var nominal: Double? = nil
    /// «share», «etf»… — только у прочих активов; у облигаций сервер его не присылает.
    var instrument_type: String? = nil
    /// Эмитент: «ХК Новотранс», «ОФЗ».
    var issuer: String? = nil
    /// Кредитный рейтинг «AA+» из репозитория Банка России; nil — не найден, у ОФЗ его нет.
    var rating: String? = nil
    /// Отрасль словами: «Транспорт»; nil — не определена.
    var sector: String? = nil

    private enum K: String, CodingKey {
        case uid, figi, ticker, class_code, name, isin, logo, logo_color, quantity, price, nkd, average_price, value, pnl, pnl_pct, maturity, nominal, instrument_type, issuer, rating, sector
    }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: K.self)
        func str(_ k: K) -> String? { (try? c.decodeIfPresent(String.self, forKey: k)) ?? nil }
        func dbl(_ k: K) -> Double? { (try? c.decodeIfPresent(Double.self, forKey: k)) ?? nil }
        uid = str(.uid); figi = str(.figi); ticker = str(.ticker); class_code = str(.class_code)
        name = str(.name); isin = str(.isin); logo = str(.logo); logo_color = str(.logo_color)
        quantity = dbl(.quantity) ?? 0; price = dbl(.price); nkd = dbl(.nkd); average_price = dbl(.average_price)
        value = dbl(.value) ?? 0; pnl = dbl(.pnl); pnl_pct = dbl(.pnl_pct)
        maturity = str(.maturity); nominal = dbl(.nominal); instrument_type = str(.instrument_type)
        issuer = str(.issuer); rating = str(.rating); sector = str(.sector)
    }
}

/// Обзор счёта песочницы: стоимость, доход, график за период и облигации (GET /v1/accounts/{id}/overview).
struct BOverview: Decodable, Equatable {
    var account_id: String = ""
    var period: String = ""
    /// Стоимость счёта с НКД.
    var total: Double = 0
    var cash: Double = 0
    /// Рубли без заблокированных под активные заявки; nil — сервер их не прислал.
    var free_cash: Double? = nil
    var bonds_value: Double = 0
    var invested: Double = 0
    /// Доход за всё время.
    var pnl: Double = 0
    var pnl_pct: Double = 0
    /// Изменение стоимости за выбранный период.
    var change_period: Double = 0
    var series: [BPoint] = []
    var positions: [BOverviewPosition] = []
    /// Доли эмитентов в стоимости счёта, крупные сверху.
    var issuers: [BIssuerShare] = []
    /// Лимит на одну компанию из правил клиента, %.
    var issuer_limit_pct: Double? = nil
    /// Акции, фонды и прочее, кроме облигаций и рублей: клиент мог купить их в приложении брокера.
    var other_assets: [BOverviewPosition] = []

    private enum K: String, CodingKey { case account_id, period, total, cash, free_cash, bonds_value, invested, pnl, pnl_pct, change_period, series, positions, issuers, issuer_limit_pct, other_assets }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: K.self)
        func dbl(_ k: K) -> Double { ((try? c.decodeIfPresent(Double.self, forKey: k)) ?? nil) ?? 0 }
        account_id = ((try? c.decodeIfPresent(String.self, forKey: .account_id)) ?? nil) ?? ""
        period = ((try? c.decodeIfPresent(String.self, forKey: .period)) ?? nil) ?? ""
        total = dbl(.total); cash = dbl(.cash); bonds_value = dbl(.bonds_value); invested = dbl(.invested)
        pnl = dbl(.pnl); pnl_pct = dbl(.pnl_pct); change_period = dbl(.change_period)
        series = Self.lossy(c, .series)
        positions = Self.lossy(c, .positions)
        issuers = Self.lossy(c, .issuers)
        issuer_limit_pct = (try? c.decodeIfPresent(Double.self, forKey: .issuer_limit_pct)) ?? nil
        free_cash = (try? c.decodeIfPresent(Double.self, forKey: .free_cash)) ?? nil
        other_assets = Self.lossy(c, .other_assets)
    }
    /// Испорченный элемент пропускаем, а не роняем весь ответ.
    private static func lossy<E: Decodable>(_ c: KeyedDecodingContainer<K>, _ k: K) -> [E] {
        guard var arr = try? c.nestedUnkeyedContainer(forKey: k) else { return [] }
        var out: [E] = []
        while !arr.isAtEnd {
            if let e = try? arr.decode(E.self) { out.append(e) }
            else if (try? arr.decode(JSONValue.self)) == nil { break }
        }
        return out
    }
}
/// Событие ленты агента: наблюдение или предложение сделок, которое клиент подтверждает.
struct BAgentEvent: Codable, Identifiable, Equatable {
    struct Instrument: Codable, Equatable { var name: String? = nil; var logo: String? = nil; var logo_color: String? = nil }
    struct Action: Codable, Equatable {
        var side: String? = nil
        var name: String? = nil
        var instrument_id: String? = nil
        var quantity: Double? = nil
        var amount_rub: Double? = nil
        var logo: String? = nil
        var logo_color: String? = nil
        var status: String? = nil
        var message: String? = nil
    }
    let id: String
    var created_at: String? = nil
    var kind: String? = nil
    var title: String? = nil
    var text: String? = nil
    /// new — ждёт решения клиента; info — к сведению; confirmed, partial, failed — отправлено; dismissed — отклонено.
    var status: String? = nil
    var instruments: [Instrument]? = nil
    var actions: [Action]? = nil
    var total_sell_rub: Double? = nil
    var total_buy_rub: Double? = nil
    /// Факт события строкой «что — сколько»: значение сервер отдаёт готовым к показу.
    struct Fact: Codable, Equatable { var label: String; var value: String }
    /// Факты вместо абзаца текста; у старых событий их нет.
    var facts: [Fact]? = nil
    /// Источник новости: название издания и ссылка на публикацию.
    var source_title: String? = nil
    var source_url: String? = nil
    var waits: Bool { ["new", "partial", "failed"].contains(status ?? "") && !(actions ?? []).isEmpty }
}
struct BAgentFeed: Decodable { var events: [BAgentEvent] = []; var checked_at: String? = nil; var new_count: Int? = nil }
/// Архив «Мониторинга»: публикации за период, в которых радар нашёл эмитента из списка наблюдения. Свежие сверху.
struct BNewsArchive: Decodable, Equatable {
    /// Эмитент и код его выпуска: по коду находим бумагу на счёте клиента.
    struct Issuer: Decodable, Equatable { var name: String? = nil; var isin: String? = nil }
    struct Item: Decodable, Equatable, Identifiable {
        let id: String
        var title: String? = nil
        var source: String? = nil
        var url: String? = nil
        var published_at: String? = nil
        var issuers: [Issuer]? = nil
        var facts: [BAgentEvent.Fact]? = nil
    }
    var items: [Item] = []
    /// Когда радар последний раз разбирал ленты.
    var checked_at: String? = nil
    /// Сколько публикаций радар разобрал за период; в списке те, где найден эмитент.
    var processed: Int? = nil
    var days: Int? = nil
}
struct BRebalancePlan: Codable, Equatable {
    let account_id: String
    var event: BAgentEvent
}

/// Средневзвешенная доходность облигаций на счёте: основа прогноза целей.
struct BTaxPosition: Decodable, Equatable, Identifiable {
    let name: String
    var instrument_id: String? = nil
    var logo: String? = nil
    var logo_color: String? = nil
    let quantity: Int
    let gain_rub: Double
    let gain_tax_rub: Double
    var coupons_rub: Double? = nil
    var coupon_tax_rub: Double? = nil
    /// Купоны за 12 месяцев по году выплаты: от года зависит ставка.
    var coupons_by_year: [BTaxYearCoupons]? = nil
    var id: String { instrument_id ?? name }
}
struct BTaxYearCoupons: Decodable, Equatable { let year: Int; let coupons_rub: Double }
/// Ступень шкалы НДФЛ: ставка на часть годового дохода от from_rub до to_rub; у последней верхней границы нет.
struct BTaxBracket: Decodable, Equatable { let from_rub: Double; var to_rub: Double? = nil; let rate_pct: Double }
struct BTaxOperation: Decodable, Equatable { let date: String; let title: String; let amount_rub: Double }
extension BTaxSummary {
    /// Прогноз купонов пришёл целиком. Старый сервер купонов по годам не присылает.
    var isComplete: Bool { forecast_years != nil || forecast_coupons_rub != nil }
}
struct BTaxSummary: Decodable, Equatable {
    let year: Int
    let withheld_rub: Double
    let coupon_tax_paid_rub: Double
    let coupons_received_rub: Double
    var forecast_coupons_rub: Double? = nil
    var forecast_tax_rub: Double? = nil
    let unrealized_gain_rub: Double
    let unrealized_tax_rub: Double
    let rate_pct: Double
    let high_rate_pct: Double
    let threshold_rub: Double
    let positions: [BTaxPosition]
    let operations: [BTaxOperation]
    /// Купоны прогноза по году выплаты.
    var forecast_years: [BTaxYearCoupons]? = nil
    /// С этого года доход от облигаций складывается с зарплатой и облагается по шкале `scale`.
    var progressive_from_year: Int? = nil
    var scale: [BTaxBracket]? = nil
    /// Сколько удерживает брокер и после перехода на шкалу; разницу доначисляет ФНС.
    var agent_rate_pct: Double? = nil
    var law_note: String? = nil
    /// Результат продаж и погашений этого года: прибыль или убыток; nil — посчитать не удалось.
    var realized_gain_rub: Double? = nil
    /// Налог, удержанный в этом году не с купонов.
    var sale_tax_paid_rub: Double? = nil
}
struct BPortfolioYield: Decodable, Equatable { var yield_pct: Double? = nil; var after_tax_pct: Double? = nil; let covered_pct: Double }

/// Выпуск в каталоге раздела «Облигации».
struct BCatalogBond: Decodable, Equatable, Identifiable {
    let instrument_id: String
    let name: String
    let issuer: String
    var logo: String? = nil
    var logo_color: String? = nil
    let yield_pct: Double
    let price_pct: Double
    let price_rub: Double
    var maturity: String? = nil
    var rating: String? = nil
    let gov: Bool
    var id: String { instrument_id }
}
struct BBondCatalog: Decodable, Equatable { let picks: [BCatalogBond]; let bonds: [BCatalogBond] }

struct BBondCoupon: Decodable, Equatable { let date: String; var amount_rub: Double? = nil }
struct BBondChart: Decodable, Equatable {
    struct Point: Decodable, Equatable { let t: String; let price_pct: Double }
    let instrument_id: String
    let period: String
    let points: [Point]
    var change_pct: Double? = nil
}
struct BBondOrderBook: Decodable, Equatable {
    struct Level: Decodable, Equatable, Hashable { let price_pct: Double; let quantity: Int }
    let instrument_id: String
    let bids: [Level]
    let asks: [Level]
}

/// Карточка облигации: параметры выпуска, цена, доходность, купоны, оферта, рейтинг и позиция на счёте.
struct BBondCard: Decodable, Equatable {
    let instrument_id: String
    let name: String
    let ticker: String
    let isin: String
    let issuer: String
    var logo: String? = nil
    var logo_color: String? = nil
    let nominal_rub: Double
    let lot: Int
    var price_pct: Double? = nil
    var price_rub: Double? = nil
    var nkd_rub: Double? = nil
    var yield_pct: Double? = nil
    var coupon_rate_pct: Double? = nil
    var coupons_per_year: Int? = nil
    var next_coupon_date: String? = nil
    var next_coupon_rub: Double? = nil
    let floating: Bool
    let amortization: Bool
    var maturity: String? = nil
    var offer_date: String? = nil
    var offer_kind: String? = nil
    let qualified_only: Bool
    let trading: Bool
    var rating: String? = nil
    var rating_agency: String? = nil
    var rating_date: String? = nil
    var held_quantity: Int? = nil
    var held_value_rub: Double? = nil
    var held_pnl_rub: Double? = nil
    var held_pnl_pct: Double? = nil
    var coupons: [BBondCoupon]? = nil
}

struct BBondNews: Decodable {
    struct Instrument: Decodable, Identifiable {
        var id: String { ticker }
        let ticker: String
        let name: String
    }
    struct Reaction: Decodable {
        let from_date: String
        let to_date: String
        let price_change_pct: Double
        let benchmark_change_pct: Double
        let excess_change_pp: Double
    }
    struct Market: Decodable {
        let benchmark: String
        let correlation: Double?
        let observations: Int
        let from_date: String?
        let to_date: String?
        let reaction: Reaction?
        let note: String
    }
    struct Bond: Decodable, Identifiable {
        var id: String { ticker }
        let name: String
        let ticker: String
        let relation: String
        let market: Market
    }
    struct Article: Decodable, Identifiable {
        let id: String
        let title: String
        let summary: String
        let url: String
        let source: String
        let published_at: String
        let topic: String
        let importance_reason: String?
        let bonds: [Bond]
    }
    struct Source: Decodable, Identifiable {
        var id: String { source }
        let source: String
        let available: Bool
        let fetched_at: String?
        let error: String?
    }
    let articles: [Article]
    let sources: [Source]
    let portfolio_note: String
    let checked_at: String
    let methodology: String
    let instruments: [Instrument]?
}

struct BBondNewsChart: Decodable {
    struct Point: Decodable, Identifiable {
        var id: String { date }
        let date: String
        let price: Double
        let benchmark: Double
        let price_change_pct: Double
        let benchmark_change_pct: Double
    }
    struct Event: Decodable, Identifiable {
        let id: String
        let title: String
        let summary: String
        let url: String
        let source: String
        let published_at: String
        let topic: String
        let importance_reason: String?
        let date: String
        let relation: String
        let reaction: BBondNews.Reaction?
    }
    let ticker: String
    let name: String
    let points: [Point]
    let events: [Event]
    let market: BBondNews.Market
    let sources: [BBondNews.Source]
    let checked_at: String
    let note: String
    let methodology: String
}
struct BAgentEventWrap: Decodable { var event: BAgentEvent? = nil }

/// Диапазоны бегунков конструктора на экране сборки: срок профиля и доходность, достижимая на выбранный срок.
struct BConstructorRange: Decodable, Equatable {
    let horizon_months: Int
    /// Срок, на который посчитан диапазон.
    let term_months: Int
    var yield_min_pct: Double? = nil
    var yield_max_pct: Double? = nil
    var yield_profile_pct: Double? = nil
    /// Почему диапазона нет: например, на этот срок нет подходящих облигаций.
    var note: String? = nil
    /// Что ограничивает максимум доходности: строки «что — сколько» с готовыми значениями и совет одной фразой.
    var limits: [BAgentEvent.Fact]? = nil
    var limits_hint: String? = nil
}

struct BBuild: Decodable {
    let reply: String
    var cash: Double? = nil
    var market_closed: Bool? = nil
    var basket: BBasket? = nil
}
struct BIssuerShare: Decodable, Equatable, Identifiable {
    var id: String { name }
    let name: String
    var value: Double = 0
    var share_pct: Double = 0
    var over_limit: Bool? = nil
}
struct BContextMsg: Codable, Equatable { let role: String; let content: String }
struct BChatReply: Decodable {
    let reply: String
    let events: [BEvent]
    let table: BTable?
    let order: BOrder?
    var failed: Bool? = nil
    // Контекст возвращаем серверу как есть; сжатие происходит на сервере и клиенту не показывается.
    var context: [BContextMsg]? = nil
    var suggestion: String? = nil
    var basket: BBasket? = nil
    /// Поручение, понятое из сообщения клиента: карточка с кнопкой «Сохранить».
    var instruction: BInstructionCard? = nil
    var rebalance: BRebalancePlan? = nil
}
/// Как агент понял поручение. Сохраняет его клиент: карточка возвращается серверу как есть.
struct BInstructionCard: Codable, Equatable {
    var kind: String
    var text: String
    var title: String
    var value: String
    var effect: String
    var raw: String? = nil
    var due_date: String? = nil
    var amount_rub: Double? = nil
    /// Как сейчас на счёте то, о чём поручение.
    var now: String? = nil
}
struct BModelInfo: Decodable, Equatable {
    struct Option: Decodable, Equatable, Identifiable { let id: String; let paid: Bool }
    let selected: String
    let options: [Option]
    let fallback: [String]
}

extension BModelInfo.Option {
    var title: String {
        switch id {
        case "openai/gpt-4o-mini": return "GPT-4o mini"
        case "openai/gpt-oss-120b", "openai/gpt-oss-120b:free": return "GPT-OSS 120B"
        case "openai/gpt-oss-20b:free": return "GPT-OSS 20B"
        case "openrouter/free": return "Автовыбор бесплатной модели"
        default: return id.split(separator: "/").last.map(String.init) ?? id
        }
    }
}

struct BTradingMode: Decodable, Equatable {
    struct Option: Decodable, Equatable, Identifiable {
        let id: String
        let label: String
        let enabled: Bool
        let reason: String
    }
    let selected: String
    let options: [Option]
    let production_trading: Bool
    let max_trade_amount_rub: Double
    let confirmation_required: Bool
}

struct BChatStreamEvent: Decodable {
    let type: String
    var text: String? = nil
    var result: BChatReply? = nil
}
struct BActiveOrder: Decodable, Equatable, Identifiable {
    let id: String, instrument: String, mode: String, status: String, lots: String, executed: String, price: String
    var direction: String? = nil
    var currency: String? = nil
    var logo: String? = nil
    var logo_color: String? = nil
    /// Количество в штуках (лоты × размер лота) — для строки «10 шт по 32 ₽».
    var quantity: Int? = nil
    /// "stop" — отложенная заявка (стоп-лимит, стоп-маркет, тейк-профит).
    var kind: String? = nil
    /// Цена, которую ждёт отложенная заявка, за одну бумагу в рублях.
    var stop_price: String? = nil
    /// Накопленный купон на весь объём заявки.
    var accrued_rub: Double? = nil
    /// ISIN облигации или тикер другой бумаги.
    var code: String? = nil
    /// «ТИКЕР_КЛАСС» облигации: по нему открывается её карточка.
    var instrument_id: String? = nil
    var isActive: Bool { !["EXECUTION_REPORT_STATUS_FILL", "EXECUTION_REPORT_STATUS_CANCELLED", "EXECUTION_REPORT_STATUS_REJECTED"].contains(status) && !id.isEmpty }
}
/// Данные для изменения активной заявки: остаток лотов и цена за бумагу в единицах ввода.
struct BOrderChangeForm: Decodable, Equatable {
    let order_id: String, instrument: String
    var direction: String? = nil
    let lots: Int, lot_size: Int
    /// Проценты номинала у облигации, рубли у остальных бумаг.
    let price: String, price_type: String, price_unit: String
    var price_step: String? = nil
    var nominal_rub: Double? = nil
    var logo: String? = nil
    var logo_color: String? = nil
    /// Последняя цена рынка в тех же единицах, что и price.
    var last_price: String? = nil
    /// Свободные деньги для покупки без учёта этой заявки; у продажи — сколько лотов можно продать.
    var buy_money_rub: Double? = nil
    var sell_max_lots: Int? = nil
}
/// Исполненная операция счёта: покупка, продажа, купон, пополнение.
struct BDeal: Decodable, Equatable, Identifiable {
    let id: String
    var time: String? = nil
    var kind: String? = nil
    var name: String? = nil
    var logo: String? = nil
    var logo_color: String? = nil
    /// money_in, money_out, fee, tax — строка без бумаги со своим значком; nil — логотип бумаги.
    var icon: String? = nil
    var quantity: Int? = nil
    var amount: Double? = nil
    /// Раздел для фильтров: trade, fee, tax, varmargin, income, money_in, money_out, other.
    var category: String? = nil
    /// bond, share, etf… — вид бумаги для заголовка «Покупка 1 облигации …».
    var instrument_type: String? = nil
    var lots: Int? = nil
    /// Результат продажи без комиссий: рубли со знаком и процент от расхода на проданное (без знака).
    var result_rub: Double? = nil
    var result_pct: Double? = nil
    /// Окно операции: цена за бумагу, накопленный купон в сумме, комиссия сделки и сделки на бирже.
    var price: Double? = nil
    var accrued_rub: Double? = nil
    var fee_rub: Double? = nil
    var trades: [BDealTrade]? = nil
}
struct BDealTrade: Decodable, Equatable {
    var time: String? = nil
    let quantity: Int
    let price: Double
}
struct BHistoryOrder: Decodable, Equatable, Identifiable {
    var id: String { request_id }
    let request_id: String, time: String, instrument_name: String, instrument_id: String, mode: String
    let quantity: Int
    var direction: String? = nil
    let price: String?
    let status: String
    let exchange_id: String
    let result: JSONValue?
    var logo: String? = nil
    var logo_color: String? = nil
}
struct BKnowledge: Decodable {
    struct Stats: Decodable { let documents: Int; let chunks: Int; let backend: String }
    let stats: Stats
    let documents: [JSONValue]
}
struct BSearchHit: Decodable, Identifiable { var id: String { title + excerpt.prefix(20) }; let title: String; let score: Double; let excerpt: String; let url: String }
struct BChunk: Decodable, Identifiable { let id: String; let title: String; let agency: String; let excerpt: String; let url: String }
struct BChatAttachment: Codable {
    let document_id: String
    let filename: String
    let mime_type: String
    let size_bytes: Int
    let pages: Int
    let rows: Int
}

struct BChatAttachmentContent: Decodable {
    let filename: String
    let mime_type: String
    let content_base64: String
}

struct BIngest: Decodable { let document_id: String; let chunks: Int; let pages: Int?; let rows: Int?; let columns: Int? }
struct BTool: Decodable, Identifiable { var id: String { name }; let name: String; let description: String; let allowed: Bool; let reason: String }
struct BDiagnostics: Decodable { let allowed: Int; let blocked: Int; let tools: [BTool] }

enum BackendError: LocalizedError {
    case badURL, http(Int, String), unauthorized
    var errorDescription: String? {
        switch self {
        case .badURL: return "Неверный адрес бэкенда"
        case .unauthorized: return "Нужен вход"
        case .http(let status, let detail):
            if status == 0 || (500...599).contains(status) {
                return "Сервис временно недоступен. Попробуйте немного позже."
            }
            if let message = Self.readableDetail(detail) { return message }
            switch status {
            case 403: return "Действие недоступно для этого аккаунта."
            case 404: return "Не удалось найти запрошенные данные."
            case 409: return "Данные изменились. Обновите экран и повторите действие."
            case 429: return "Слишком много запросов. Подождите немного."
            default: return "Не удалось выполнить действие. Проверьте данные и попробуйте ещё раз."
            }
        }
    }

    static func readableDetail(_ detail: String) -> String? {
        let message = detail.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !message.isEmpty, message.count <= 350,
              message.range(of: "[А-Яа-яЁё]", options: .regularExpression) != nil,
              message.range(
                of: #"(?i)https?://|</?[a-z]|traceback|\bhttp\b|\b(?:[a-z]+(?:error|exception|rejected))\s*:|^\s*[45]\d{2}\b"#,
                options: .regularExpression
              ) == nil else { return nil }
        return message
    }
}

/// Пул соединений для записи. nginx закрывает простаивающее keep‑alive через 75 с, а POST
/// система сама не повторяет: после простоя сообщение в чат терялось до сервера
/// («Не удалось получить ответ», в логах nginx запроса нет). После 50 с тишины берём новый пул.
final class WriteSessions: @unchecked Sendable {
    static let shared = WriteSessions()
    static let idleLimit: TimeInterval = 50
    private let lock = NSLock()
    private var session: URLSession?
    private var lastUse = Date.distantPast

    func current(now: Date = Date()) -> URLSession {
        lock.lock(); defer { lock.unlock() }
        if session == nil || now.timeIntervalSince(lastUse) > Self.idleLimit {
            session?.finishTasksAndInvalidate()
            session = URLSession(configuration: .default)
        }
        lastUse = now
        return session!
    }

    func touch(now: Date = Date()) { lock.lock(); lastUse = now; lock.unlock() }
}

struct BackendClient {
    var config: BackendConfig
    var session: URLSession = .shared

    /// Запись идёт через свежий пул после простоя; подменённую тестами сессию не трогаем.
    private var writeSession: URLSession { session === URLSession.shared ? WriteSessions.shared.current() : session }

    private func url(_ path: String) throws -> URL {
        var base = config.baseURL.trimmingCharacters(in: .whitespacesAndNewlines)
        #if DEBUG && targetEnvironment(simulator)
        // A separate QA bundle may use an SSH-forwarded backend while preserving
        // the normal server's account/keychain namespace. Never enabled in releases.
        if Bundle.main.bundleIdentifier?.hasSuffix(".qa") == true,
           let endpoint = ProcessInfo.processInfo.environment["TBONDS_QA_SERVER"],
           let local = URL(string: endpoint), local.scheme == "http",
           ["localhost", "127.0.0.1"].contains(local.host ?? "") {
            base = endpoint
        }
        #endif
        while base.hasSuffix("/") { base.removeLast() }
        guard let u = URL(string: base + path), u.scheme != nil else { throw BackendError.badURL }
        return u
    }

    private func send<T: Decodable>(_ method: String, _ path: String, body: Any? = nil, timeout: Double = 30, as: T.Type) async throws -> T {
        var r = URLRequest(url: try url(path), timeoutInterval: timeout)
        r.httpMethod = method
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        if !config.token.isEmpty { r.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization") }
        if let body { r.httpBody = try JSONSerialization.data(withJSONObject: body) }
        let (data, resp) = try await (method == "GET" ? session : writeSession).data(for: r)
        if method != "GET" { WriteSessions.shared.touch() }
        let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
        if code == 401 { throw BackendError.unauthorized }
        guard (200..<300).contains(code) else {
            let detail = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["detail"]
            throw BackendError.http(code, detail as? String ?? "")
        }
        do {
            return try JSONDecoder().decode(T.self, from: data)
        } catch is DecodingError {
            throw BackendError.http(502, "")
        }
    }

    struct Health: Decodable { let ok: Bool; let sandbox: Bool; let model: String }
    struct Session: Decodable { let token: String; let user: BUser }
    struct Accounts: Decodable { let selected: String?; let accounts: [BAccount]; var max_pay_in: Int? = nil }
    struct NewAccount: Decodable { let id: String }
    struct OrderWrap: Decodable { let order: BOrder?; let error: String? }
    struct Empty: Decodable {}
    struct Estimate: Decodable { let estimate: JSONValue }
    struct StateWrap: Decodable { let state: JSONValue }
    struct Active: Decodable { let orders: [BActiveOrder] }
    struct History: Decodable { let orders: [BHistoryOrder]; var deals: [BDeal]? = nil }
    struct Hits: Decodable { let results: [BSearchHit] }
    struct Chunks: Decodable { let chunks: [BChunk] }
    struct Suggestion: Decodable { let suggestion: String }
    struct Declaration: Decodable { let declaration: JSONValue? }
    struct BasketWrap: Decodable { var basket: BBasket? = nil }
    /// Список напоминаний; испорченный элемент пропускаем, а не роняем весь ответ.
    struct Reminders: Decodable {
        var reminders: [BReminder] = []
        private enum K: String, CodingKey { case reminders }
        init(from d: Decoder) throws {
            let c = try d.container(keyedBy: K.self)
            guard var arr = try? c.nestedUnkeyedContainer(forKey: .reminders) else { return }
            while !arr.isAtEnd {
                if let r = try? arr.decode(BReminder.self) { reminders.append(r) }
                else if (try? arr.decode(JSONValue.self)) == nil { break }
            }
        }
    }

    func health() async throws -> Health { try await send("GET", "/v1/health", as: Health.self) }

    struct Me: Decodable { let user: BUser }
    struct ProfileState: Decodable { let state: AppSnapshot?; let revision: Int }
    struct StateRevision: Decodable { let revision: Int }
    struct ChatHistory: Decodable { let messages: [SavedChatMessage]; let context: [BContextMsg]; let revision: Int? }
    func authenticate(username: String, password: String, register: Bool) async throws -> Session {
        try await send("POST", register ? "/v1/auth/register" : "/v1/auth/login", body: ["username":username,"password":password], as: Session.self)
    }
    func me() async throws -> BUser { try await send("GET", "/v1/auth/me", as: Me.self).user }
    func profileState() async throws -> ProfileState { try await send("GET", "/v1/state", as: ProfileState.self) }
    func saveProfile(_ snapshot: AppSnapshot, revision: Int) async throws -> Int {
        let body = try JSONSerialization.jsonObject(with: JSONEncoder().encode(snapshot))
        return try await send("PUT", "/v1/state", body: ["state": body, "revision": revision], as: StateRevision.self).revision
    }
    func chatHistory() async throws -> ChatHistory { try await send("GET", "/v1/chat/history", as: ChatHistory.self) }
    func clearHistory() async throws { _ = try await send("DELETE", "/v1/chat/history", as: Empty.self) }

    func accounts() async throws -> Accounts { try await send("GET", "/v1/accounts", as: Accounts.self) }
    func createAccount(name: String) async throws -> String { try await send("POST", "/v1/accounts", body: ["name": name], as: NewAccount.self).id }
    func payIn(_ id: String, rub: Int) async throws { _ = try await send("POST", "/v1/accounts/\(id)/pay-in", body: ["amount_rub": rub], as: Empty.self) }
    func portfolio(_ id: String) async throws -> BPortfolio { try await send("GET", "/v1/accounts/\(id)/portfolio", as: BPortfolio.self) }
    /// Обзор счёта: period — day, week, month, 6m, year или all. Старый сервер без метода отвечает 404.
    func overview(accountId id: String, period: String) async throws -> BOverview {
        try await send("GET", "/v1/accounts/\(id)/overview?period=\(period)", timeout: 60, as: BOverview.self)
    }
    func putDeclaration(_ d: [String: Any]) async throws { _ = try await send("PUT", "/v1/declaration", body: d, as: Empty.self) }
    func logout() async throws { _ = try await send("POST", "/v1/auth/logout", as: Empty.self) }
    func select(_ id: String) async throws { _ = try await send("POST", "/v1/accounts/\(id)/select", as: Empty.self) }
    func model() async throws -> BModelInfo { try await send("GET", "/v1/model", timeout: 8, as: BModelInfo.self) }
    func setModel(_ m: String) async throws -> BModelInfo { try await send("PUT", "/v1/model", body: ["model": m], timeout: 10, as: BModelInfo.self) }
    func tradingMode() async throws -> BTradingMode { try await send("GET", "/v1/trading-mode", timeout: 8, as: BTradingMode.self) }
    func monitoringSettings(_ id: String, environment: String) async throws -> BMonitoringSettingsResponse {
        try await send("GET", "/v1/accounts/\(id)/monitoring-settings?environment=\(environment)", timeout: 10, as: BMonitoringSettingsResponse.self)
    }
    func saveMonitoringSettings(_ id: String, environment: String, revision: Int, settings: BMonitoringSettings,
                                start: Bool? = nil) async throws -> BMonitoringSettingsResponse {
        let update = BMonitoringSettingsUpdate(revision: revision, settings: settings, start_monitoring: start)
        let body = try JSONSerialization.jsonObject(with: JSONEncoder().encode(update))
        return try await send("PUT", "/v1/accounts/\(id)/monitoring-settings?environment=\(environment)", body: body, timeout: 10, as: BMonitoringSettingsResponse.self)
    }
    func registerPushDevice(_ id: String, token: String, environment: String) async throws {
        _ = try await send("PUT", "/v1/push/device", body: ["installation_id": id, "token": token, "environment": environment], timeout: 10, as: Empty.self)
    }
    func unregisterPushDevice(_ id: String) async throws {
        _ = try await send("DELETE", "/v1/push/device?installation_id=\(id)", timeout: 10, as: Empty.self)
    }
    func scheduleTestAlert(_ id: String, installation: String) async throws -> BTestAlert {
        try await send("POST", "/v1/accounts/\(id)/test-alert", body: ["installation_id": installation], timeout: 10, as: BTestAlert.self)
    }
    func monitoringAlert(_ id: String) async throws -> BAgentEvent? {
        try await send("GET", "/v1/agent/alerts/\(id)", timeout: 10, as: BAgentEventWrap.self).event
    }
    func setTradingMode(_ mode: String) async throws -> BTradingMode {
        try await send("PUT", "/v1/trading-mode", body: ["mode": mode], as: BTradingMode.self)
    }
    func suggestion() async throws -> String { try await send("GET", "/v1/chat/suggestion", as: Suggestion.self).suggestion }
    func confirmDeclaration() async throws -> JSONValue? { try await send("POST", "/v1/declaration/confirm", as: Declaration.self).declaration }
    func declaration() async throws -> JSONValue? { try await send("GET", "/v1/declaration", as: Declaration.self).declaration }
    func estimate(_ id: String) async throws -> JSONValue { try await send("POST", "/v1/order/estimate", body: ["request_id": id], timeout: 60, as: Estimate.self).estimate }
    func orderInstruments(_ query: String) async throws -> [BOrderInstrument] {
        var components = URLComponents()
        components.queryItems = [URLQueryItem(name: "query", value: query)]
        return try await send("GET", "/v1/order/instruments?" + (components.percentEncodedQuery ?? ""), timeout: 25, as: BOrderInstruments.self).instruments
    }
    func orderForm(_ id: String, direction: String) async throws -> BOrderForm {
        var components = URLComponents()
        components.queryItems = [URLQueryItem(name: "instrument_id", value: id), URLQueryItem(name: "direction", value: direction)]
        return try await send("GET", "/v1/order/form?" + (components.percentEncodedQuery ?? ""), timeout: 45, as: BOrderForm.self)
    }
    func manualOrder(_ body: [String: Any]) async throws -> OrderWrap { try await send("POST", "/v1/order/manual", body: body, as: OrderWrap.self) }
    func activeOrders() async throws -> [BActiveOrder] { try await send("GET", "/v1/orders/active", timeout: 60, as: Active.self).orders }
    func orderChangeForm(_ id: String) async throws -> BOrderChangeForm {
        try await send("GET", "/v1/orders/\(id)/change-form", timeout: 60, as: BOrderChangeForm.self)
    }
    func orderState(_ id: String) async throws -> JSONValue { try await send("GET", "/v1/orders/\(id)/state", timeout: 60, as: StateWrap.self).state }
    func replaceOrder(_ id: String, quantity: Int, price: String, priceType: String) async throws -> JSONValue {
        try await send("POST", "/v1/orders/\(id)/replace", body: ["quantity": quantity, "price": price, "price_type": priceType, "confirm": true], timeout: 60, as: StateWrap.self).state
    }
    func cancelStopOrder(_ id: String) async throws -> JSONValue {
        try await send("POST", "/v1/stop-orders/\(id)/cancel", body: ["confirm": true], timeout: 60, as: StateWrap.self).state
    }
    func cancelActive(_ id: String) async throws -> JSONValue { try await send("POST", "/v1/orders/\(id)/cancel", body: ["confirm": true], timeout: 60, as: StateWrap.self).state }
    func history() async throws -> (orders: [BHistoryOrder], deals: [BDeal]) {
        let h = try await send("GET", "/v1/orders/history", as: History.self)
        return (h.orders, h.deals ?? [])
    }
    func knowledge() async throws -> BKnowledge { try await send("GET", "/v1/knowledge", timeout: 60, as: BKnowledge.self) }
    func search(_ q: String, mode: String) async throws -> [BSearchHit] { try await send("POST", "/v1/knowledge/search", body: ["query": q, "mode": mode], timeout: 90, as: Hits.self).results }
    func chunks() async throws -> [BChunk] { try await send("GET", "/v1/knowledge/chunks", timeout: 60, as: Chunks.self).chunks }
    func upload(name: String, mime: String?, data: Data) async throws -> BIngest {
        var body: [String: Any] = ["filename": name, "content_base64": data.base64EncodedString()]
        if let mime { body["mime_type"] = mime }
        return try await send("POST", "/v1/knowledge/documents", body: body, timeout: 300, as: BIngest.self)
    }
    func attachToChat(id: UUID, name: String, mime: String?, data: Data) async throws -> SavedChatMessage {
        var body = ["id": id.uuidString, "filename": name, "content_base64": data.base64EncodedString()]
        if let mime { body["mime_type"] = mime }
        return try await send("POST", "/v1/chat/attachments", body: body, timeout: 300, as: SavedChatMessage.self)
    }

    func chatAttachment(id: UUID) async throws -> BChatAttachmentContent {
        try await send("GET", "/v1/chat/attachments/\(id)", timeout: 90, as: BChatAttachmentContent.self)
    }

    func indexText(_ t: String) async throws -> BIngest { try await send("POST", "/v1/knowledge/text", body: ["text": t], timeout: 300, as: BIngest.self) }
    func diagnostics() async throws -> BDiagnostics { try await send("GET", "/v1/diagnostics/mcp", timeout: 90, as: BDiagnostics.self) }
    func chat(_ messages: [[String: String]]) async throws -> BChatReply {
        try await send("POST", "/v1/chat", body: ["messages": messages], timeout: 240, as: BChatReply.self)
    }

    @MainActor
    func streamChat(_ messages: [[String: String]], receive: (BChatStreamEvent) -> Void) async throws -> BChatReply {
        // Сервер шлёт keepalive каждые 10 с: 45 с тишины — обрыв сети, а не долгий ответ.
        var request = URLRequest(url: try url("/v1/chat/stream"), timeoutInterval: 45)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("text/event-stream", forHTTPHeaderField: "Accept")
        request.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
        request.httpBody = try JSONSerialization.data(withJSONObject: ["messages": messages])
        let (bytes, response) = try await writeSession.bytes(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        if status == 401 { throw BackendError.unauthorized }
        guard (200..<300).contains(status) else { throw BackendError.http(status, "Не удалось получить ответ") }
        defer { WriteSessions.shared.touch() }
        for try await line in bytes.lines {
            try Task.checkCancellation()
            WriteSessions.shared.touch()
            guard line.hasPrefix("data: ") else { continue }
            let event = try JSONDecoder().decode(BChatStreamEvent.self, from: Data(line.dropFirst(6).utf8))
            if event.type == "error" { throw BackendError.http(502, event.text ?? "Не удалось получить ответ") }
            receive(event)
            if event.type == "done", let result = event.result { return result }
        }
        throw URLError(.networkConnectionLost)
    }
    func order() async throws -> BOrder? { try await send("GET", "/v1/order", as: OrderWrap.self).order }
    func confirm(_ id: String) async throws -> OrderWrap { try await send("POST", "/v1/order/confirm", body: ["request_id": id], timeout: 60, as: OrderWrap.self) }
    func cancel(_ id: String) async throws -> OrderWrap { try await send("POST", "/v1/order/cancel", body: ["request_id": id], as: OrderWrap.self) }
    /// Напоминания об офертах, коллах и погашениях. Старый сервер без этого метода отвечает 404.
    func reminders() async throws -> [BReminder] { try await send("GET", "/v1/portfolio/reminders", as: Reminders.self).reminders }
    /// Портфель по правилам клиента: шаг «собрал» после настройки.
    // Лента агента и поручения.
    func agentFeed() async throws -> BAgentFeed { try await send("GET", "/v1/agent/feed", as: BAgentFeed.self) }
    func newsArchive() async throws -> BNewsArchive { try await send("GET", "/v1/agent/news-archive", timeout: 15, as: BNewsArchive.self) }
    func taxes(_ id: String) async throws -> BTaxSummary { try await send("GET", "/v1/accounts/\(id)/taxes", timeout: 75, as: BTaxSummary.self) }
    func portfolioYield(_ id: String) async throws -> BPortfolioYield { try await send("GET", "/v1/accounts/\(id)/yield", timeout: 30, as: BPortfolioYield.self) }
    func bondCatalog() async throws -> BBondCatalog { try await send("GET", "/v1/bonds", timeout: 90, as: BBondCatalog.self) }
    func bondChart(_ id: String, period: String) async throws -> BBondChart {
        try await send("GET", "/v1/bonds/\(id)/chart?period=\(period)", timeout: 30, as: BBondChart.self)
    }
    func bondOrderBook(_ id: String) async throws -> BBondOrderBook { try await send("GET", "/v1/bonds/\(id)/orderbook", timeout: 20, as: BBondOrderBook.self) }
    func bondCard(_ id: String) async throws -> BBondCard { try await send("GET", "/v1/bonds/\(id)", timeout: 30, as: BBondCard.self) }
    func agentCheck() async throws -> BAgentFeed { try await send("POST", "/v1/agent/check", timeout: 120, as: BAgentFeed.self) }
    func agentConfirm(_ id: String) async throws -> BAgentEvent? {
        try await send("POST", "/v1/agent/events/\(id)/confirm", body: ["confirm": true], timeout: 150, as: BAgentEventWrap.self).event
    }
    func agentDismiss(_ id: String) async throws -> BAgentEvent? {
        try await send("POST", "/v1/agent/events/\(id)/dismiss", as: BAgentEventWrap.self).event
    }
    func addInstruction(_ card: BInstructionCard) async throws -> JSONValue? {
        var body: [String: Any] = ["text": card.text, "kind": card.kind]
        if let v = card.raw { body["value"] = v }
        if let d = card.due_date { body["due_date"] = d }
        if let a = card.amount_rub { body["amount_rub"] = a }
        return try await send("POST", "/v1/profile/instructions", body: body, as: Declaration.self).declaration
    }
    func removeInstruction(_ id: String) async throws -> JSONValue? {
        try await send("DELETE", "/v1/profile/instructions/\(id)", as: Declaration.self).declaration
    }

    /// Тело запроса сборки: сумма и выбор конструктора. Чего клиент не менял, в запросе нет.
    static func buildBody(amount: Int?, termMonths: Int? = nil, targetYield: Double? = nil) -> [String: Any] {
        var body: [String: Any] = [:]
        if let amount { body["amount_rub"] = amount }
        if let termMonths { body["term_months"] = termMonths }
        if let targetYield { body["target_yield_pct"] = targetYield }
        return body
    }
    func buildPortfolio(amount: Int?, termMonths: Int? = nil, targetYield: Double? = nil) async throws -> BBuild {
        try await send("POST", "/v1/portfolio/build",
                       body: Self.buildBody(amount: amount, termMonths: termMonths, targetYield: targetYield), timeout: 150, as: BBuild.self)
    }
    /// Адрес запроса диапазона: срок и, если клиент её ввёл, сумма покупки.
    static func constructorPath(termMonths: Int, amount: Int?) -> String {
        "/v1/portfolio/constructor?term_months=\(termMonths)" + (amount.map { "&amount_rub=\($0)" } ?? "")
    }
    /// Диапазон бегунка доходности на выбранный срок и сумму: сервер считает его по рынку несколько секунд.
    func portfolioConstructor(termMonths: Int, amount: Int?) async throws -> BConstructorRange {
        try await send("GET", Self.constructorPath(termMonths: termMonths, amount: amount), timeout: 60, as: BConstructorRange.self)
    }
    func basket() async throws -> BBasket? { try await send("GET", "/v1/basket", as: BasketWrap.self).basket }
    /// Отправляет по заявке на каждую бумагу корзины — может идти десятки секунд.
    func confirmBasket(_ id: String) async throws -> BBasket? {
        try await send("POST", "/v1/basket/confirm", body: ["request_id": id, "confirm": true], timeout: 180, as: BasketWrap.self).basket
    }
    func cancelBasket(_ id: String) async throws -> BBasket? {
        try await send("POST", "/v1/basket/cancel", body: ["request_id": id], as: BasketWrap.self).basket
    }
}
