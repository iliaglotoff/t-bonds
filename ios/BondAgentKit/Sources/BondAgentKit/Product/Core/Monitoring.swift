import Foundation

// Раздел «Мониторинг»: как события ленты раскладываются по блокам и какими словами называются.
// Сделки готовит сервер; здесь только раскладка и подписи, чтобы их проверяли тесты.

/// Блоки раздела. Порядок событий внутри блока — как в ленте сервера, свежие сверху.
struct MonitoringBoard: Equatable {
    /// Агент подготовил сделки, клиент ещё не решил.
    let decisions: [BAgentEvent]
    /// Сигналы риска по бумагам клиента, сделок по ним нет.
    let watch: [BAgentEvent]
    /// Напоминания: даты, свободные деньги, служебные события.
    let notices: [BAgentEvent]
    /// Решения клиента: подтверждённые и отклонённые предложения.
    let history: [BAgentEvent]

    /// Виды событий о риске эмитента или портфеля.
    static let riskKinds: Set<String> = ["rating", "credit_radar", "issuer_weekly_risk", "issuer_news", "issuer_limit", "yield", "gov_share"]

    /// held — названия бумаг на счёте; nil, пока портфель не загружен. Сигнал по проданной бумаге
    /// остаётся в ленте как сведение, но «под наблюдением» и в итоге раздела не числится.
    init(_ events: [BAgentEvent], held: Set<String>? = nil) {
        var decisions: [BAgentEvent] = [], watch: [BAgentEvent] = [], notices: [BAgentEvent] = [], history: [BAgentEvent] = []
        for event in events {
            let offered = !(event.actions ?? []).isEmpty
            switch event.status ?? "" {
            case "confirmed": history.append(event)
            case "dismissed": if offered { history.append(event) }
            default:
                if event.waits { decisions.append(event) }
                else if Self.riskKinds.contains(event.kind ?? ""), !Self.sold(event, held: held) { watch.append(event) }
                else { notices.append(event) }
            }
        }
        // Тот же факт приходит дважды: уведомлением и предложением со сделками. В наблюдении его не повторяем.
        self.decisions = decisions
        self.watch = watch.filter { Self.proposal(for: $0, in: decisions) == nil }
        self.notices = notices
        self.history = history
    }

    /// Все бумаги сигнала уже проданы. Сигнал без бумаг (о портфеле целиком) проданным не считается.
    static func sold(_ event: BAgentEvent, held: Set<String>?) -> Bool {
        guard let held else { return false }
        let names = Set((event.instruments ?? []).compactMap(\.name))
        return !names.isEmpty && names.isDisjoint(with: held)
    }

    /// Главный ответ раздела в две строки: сколько решений или сигналов и что с ними делать.
    func answer(papers: Int) -> (big: String, caption: String) {
        if !decisions.isEmpty {
            let n = decisions.count
            return ("\(n) \(plural(n, ["решение", "решения", "решений"]))", n == 1 ? "Ждёт вашего подтверждения" : "Ждут вашего подтверждения")
        }
        if !watch.isEmpty { return ("\(watch.count) \(plural(watch.count, ["сигнал", "сигнала", "сигналов"]))", watch.count == 1 ? "Решения не требует" : "Решений не требуют") }
        guard papers > 0 else { return ("Рисков нет", "Бумаг на счёте нет") }
        return ("Рисков нет", "\(papers) \(plural(papers, ["бумага", "бумаги", "бумаг"])) без замечаний")
    }

    /// Что показать по нажатию на пуш. Пуш о предложении приносит само предложение: его и показываем.
    /// Уведомление о факте заменяем предложением по тому же факту, если агент уже подготовил сделки.
    static func shown(for alert: BAgentEvent, in events: [BAgentEvent]) -> BAgentEvent {
        alert.waits ? alert : (proposal(for: alert, in: events) ?? alert)
    }

    /// Предложение со сделками по тому же факту, что и уведомление: тот же вид события и общая бумага.
    static func proposal(for alert: BAgentEvent, in events: [BAgentEvent]) -> BAgentEvent? {
        let waiting = events.filter { $0.waits && $0.kind == alert.kind && $0.id != alert.id }
        let names = Set((alert.instruments ?? []).compactMap(\.name))
        if names.isEmpty { return waiting.count == 1 ? waiting[0] : nil }
        return waiting.first { event in
            let own = Set((event.instruments ?? []).compactMap(\.name)).union((event.actions ?? []).compactMap(\.name))
            return !own.isDisjoint(with: names)
        }
    }
}

/// Состояние бумаг счёта для полосы под главным ответом: сколько бумаг ждёт решения, под наблюдением и без замечаний.
/// Считаем бумаги, а не рубли: и полоса, и подписи говорят об одном и том же.
struct MonitoringCoverage: Equatable {
    private(set) var decisions = 0
    private(set) var watch = 0
    private(set) var clear = 0

    /// positions — название бумаги и её стоимость на счёте; бумага без стоимости в счёт не идёт.
    init(board: MonitoringBoard, positions: [(name: String, value: Double)]) {
        func key(_ name: String?) -> String? {
            guard let k = name?.trimmingCharacters(in: .whitespaces).lowercased(), !k.isEmpty else { return nil }
            return k
        }
        // Решения касается бумага, которую агент предлагает продать, и остальные бумаги того же события.
        // Предложение только с покупками бумаг счёта не затрагивает.
        var waiting = Set<String>(), watched = Set<String>()
        for event in board.decisions {
            let sells = (event.actions ?? []).filter { $0.side == "sell" }
            guard !sells.isEmpty else { continue }
            waiting.formUnion(sells.compactMap { key($0.name) })
            waiting.formUnion((event.instruments ?? []).compactMap { key($0.name) })
        }
        for event in board.watch { watched.formUnion((event.instruments ?? []).compactMap { key($0.name) }) }
        for position in positions where position.value > 0 {
            let k = key(position.name)
            if let k, waiting.contains(k) { decisions += 1 }
            else if let k, watched.contains(k) { watch += 1 }
            else { clear += 1 }
        }
    }

    /// Число бумаг словами: «2 бумаги».
    static func papers(_ count: Int) -> String { "\(count) \(plural(count, ["бумага", "бумаги", "бумаг"]))" }
}

/// Архив новостей эмитентов: публикации, которые радар уже разобрал. Решений и сделок по ним нет.
enum NewsArchive {
    /// Статус строки архива: её только читают, кнопок «Держать» и «Скрыть» у неё нет.
    static let status = "archive"

    /// Публикации архива строками раздела, свежие сверху. Бумагу клиента находим по коду выпуска.
    /// Публикацию, которая уже стоит в разделе событием, не повторяем.
    static func events(_ archive: BNewsArchive?, positions: [BOverviewPosition], shown: [BAgentEvent] = []) -> [BAgentEvent] {
        let taken = Set(shown.compactMap(\.source_url))
        return (archive?.items ?? []).compactMap { item in
            if let url = item.url, taken.contains(url) { return nil }
            let codes = Set((item.issuers ?? []).compactMap(\.isin))
            let held = positions.filter { p in [p.isin, p.ticker].contains { $0.map(codes.contains) ?? false } }
            // Эмитент едет в поле текста: у строки архива текста нет, а подписи нужно имя компании.
            let issuer = (item.issuers ?? []).compactMap(\.name).filter { !$0.isEmpty }.joined(separator: ", ")
            return BAgentEvent(id: "news-archive-\(item.id)", created_at: item.published_at, kind: "issuer_news", title: item.title,
                               text: issuer, status: status, instruments: held.map { .init(name: $0.title, logo: $0.logo, logo_color: $0.logo_color) },
                               facts: item.facts, source_title: item.source, source_url: item.url)
        }
    }

    /// Подпись строки: чья это новость и день публикации. Бумагу клиента называет её логотип, поэтому
    /// у неё стоит «В портфеле»; у остальных эмитент, а когда сервер его не назвал, источник.
    static func subtitle(_ event: BAgentEvent, now: Date = Date(), timeZone: TimeZone = .current) -> String {
        let issuer = event.text ?? ""
        let lead = !(event.instruments ?? []).isEmpty ? "В портфеле" : issuer.isEmpty ? (event.source_title ?? "") : issuer
        return [lead, MonitoringText.day(event.created_at, now: now, timeZone: timeZone)].filter { !$0.isEmpty }.joined(separator: " · ")
    }

    /// Строка под заголовком блока: сколько публикаций радар разобрал за период.
    static func caption(_ archive: BNewsArchive?) -> String {
        guard let n = archive?.processed, n > 0 else { return "" }
        let days = archive?.days ?? 30
        return "\(plural(n, ["Разобрана", "Разобрано", "Разобрано"])) \(n) \(plural(n, ["публикация", "публикации", "публикаций"]))"
            + " за \(days) \(plural(days, ["день", "дня", "дней"]))"
    }

    /// Вопрос агенту о публикации. По ссылке сервер находит её сам и отвечает проверенными фактами.
    static func question(_ event: BAgentEvent) -> String {
        // Кавычки заголовка внутри «…» вопроса становятся вложенными: «„Эксперт РА“ отозвал…», а не ««Эксперт РА»….
        let headline = (event.title ?? "").split(whereSeparator: \.isNewline).joined(separator: " ")
            .replacingOccurrences(of: "«", with: "„").replacingOccurrences(of: "»", with: "“").prefix(400)
        guard let url = event.source_url, url.hasPrefix("https://"), MonitoringText.sourceLink(event) != nil else {
            return "Разбери новость «\(headline)»"
        }
        return "Разбери новость «\(headline)»\n[Публикация](\(url))"
    }
}

enum MonitoringText {
    /// Короткое имя события для метки и строки списка.
    static func tag(_ event: BAgentEvent) -> String {
        switch event.kind ?? "" {
        case "rating": return "Кредитный рейтинг"
        case "credit_radar": return "Ранний сигнал"
        case "issuer_weekly_risk": return "Недельный сигнал"
        case "issuer_news": return "Новость эмитента"
        case "issuer_limit": return "Лимит на компанию"
        case "yield": return "Доходность"
        case "gov_share": return "Доля ОФЗ"
        case "offer": return "Оферта"
        case "maturity": return "Погашение"
        case "cash": return "Свободные деньги"
        case "deadline": return "Срок поручения"
        case "rebalance": return "Ребалансировка"
        case "limit_unfilled": return "Заявка не исполнена"
        case "data_availability": return "Данные счёта"
        case "monitor_test": return "Проверка уведомлений"
        default: return "Событие"
        }
    }

    /// Подпись строки события: вид и день. Вид, который уже назван в заголовке, не повторяется.
    static func subtitle(_ event: BAgentEvent, now: Date = Date(), timeZone: TimeZone = .current) -> String {
        let tag = tag(event)
        let repeated = (event.title ?? "").lowercased().contains(tag.lowercased())
        return [repeated ? "" : tag, day(event.created_at, now: now, timeZone: timeZone)].filter { !$0.isEmpty }.joined(separator: " · ")
    }

    /// Ранний сигнал — рынок закладывает риск до решения агентства: сделки агент готовит только по выбору клиента.
    static func isEarlySignal(_ event: BAgentEvent) -> Bool { ["credit_radar", "issuer_weekly_risk"].contains(event.kind ?? "") }

    /// Что предлагает агент, одной строкой: «Продать 12 шт на 11 840 ₽ · Купить 13 шт на 11 190 ₽».
    static func summary(_ event: BAgentEvent) -> String {
        func part(_ verb: String, _ side: String) -> String? {
            let legs = (event.actions ?? []).filter { $0.side == side }
            guard !legs.isEmpty else { return nil }
            let pieces = Int(legs.reduce(0) { $0 + ($1.quantity ?? 0) })
            return "\(verb) \(pieces) шт на \(rub(legs.reduce(0) { $0 + ($1.amount_rub ?? 0) }))"
        }
        return [part("Продать", "sell"), part("Купить", "buy")].compactMap { $0 }.joined(separator: " · ")
    }

    /// Сделки предложения строками: «Продать 12 шт · 3 бумаги» и сумма.
    static func legs(_ event: BAgentEvent) -> [(label: String, value: String)] {
        func row(_ verb: String, _ side: String) -> (label: String, value: String)? {
            let legs = (event.actions ?? []).filter { $0.side == side }
            guard !legs.isEmpty else { return nil }
            let pieces = Int(legs.reduce(0) { $0 + ($1.quantity ?? 0) })
            let papers = legs.count > 1 ? " · \(legs.count) \(plural(legs.count, ["бумага", "бумаги", "бумаг"]))" : ""
            return ("\(verb) \(pieces) шт\(papers)", rub(legs.reduce(0) { $0 + ($1.amount_rub ?? 0) }))
        }
        return [row("Продать", "sell"), row("Купить", "buy")].compactMap { $0 }
    }

    /// Ссылка на публикацию-источник: только обычный веб-адрес, остальное не открываем.
    static func sourceLink(_ event: BAgentEvent) -> URL? {
        guard let raw = event.source_url, let url = URL(string: raw), let scheme = url.scheme?.lowercased(),
              ["https", "http"].contains(scheme), url.host?.isEmpty == false else { return nil }
        return url
    }

    /// Знак события без бумаги: системная иконка для серого круга.
    static func icon(_ event: BAgentEvent) -> String {
        switch event.kind ?? "" {
        case "cash": return "rublesign"
        case "offer", "maturity", "deadline": return "calendar"
        case "rebalance", "gov_share": return "chart.pie.fill"
        case "limit_unfilled": return "clock.fill"
        case "data_availability": return "arrow.triangle.2.circlepath"
        case "issuer_news": return "newspaper.fill"
        default: return "bell.fill"
        }
    }

    /// Чем закончилось решение клиента.
    static func outcome(_ event: BAgentEvent) -> String {
        switch event.status ?? "" {
        case "confirmed": return "Заявки отправлены"
        case "dismissed": return "Отклонено"
        case "partial": return "Отправлена часть заявок"
        case "failed": return "Заявки не отправлены"
        default: return ""
        }
    }

    static func date(_ iso: String?) -> Date? {
        guard let iso else { return nil }
        let fractional = ISO8601DateFormatter(); fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return fractional.date(from: iso) ?? ISO8601DateFormatter().date(from: iso)
    }

    private static func format(_ date: Date, _ pattern: String, _ zone: TimeZone) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "ru_RU"); f.timeZone = zone; f.dateFormat = pattern
        return f.string(from: date)
    }

    /// «30 ноября, 09:40».
    static func when(_ iso: String?, timeZone: TimeZone = .current) -> String {
        date(iso).map { format($0, "d MMMM, HH:mm", timeZone) } ?? ""
    }

    /// День события для строки списка: «сегодня», «вчера», «30 ноября».
    static func day(_ iso: String?, now: Date = Date(), timeZone: TimeZone = .current) -> String {
        guard let date = date(iso) else { return "" }
        var calendar = Calendar(identifier: .gregorian); calendar.timeZone = timeZone
        let days = calendar.dateComponents([.day], from: calendar.startOfDay(for: date), to: calendar.startOfDay(for: now)).day ?? 0
        return days == 0 ? "сегодня" : days == 1 ? "вчера" : format(date, "d MMMM", timeZone)
    }

    /// Строка над главным ответом: «Проверено сегодня в 09:40»; с числом бумаг — «6 бумаг проверено сегодня в 09:40».
    static func caption(checkedAt iso: String?, papers: Int = 0, now: Date = Date(), timeZone: TimeZone = .current) -> String {
        guard let checked = date(iso) else { return "Проверка ещё не проводилась" }
        let time = "\(day(iso, now: now, timeZone: timeZone)) в \(format(checked, "HH:mm", timeZone))"
        guard papers > 0 else { return "Проверено \(time)" }
        return "\(papers) \(plural(papers, ["бумага проверена", "бумаги проверены", "бумаг проверено"])) \(time)"
    }
}
